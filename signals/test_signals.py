"""python3 -m unittest discover signals"""
import datetime as dt
import json
import unittest
from unittest import mock

import bot
import cross
import figures
import report
import strategy


UTC = dt.timezone.utc


def after(c, hours=0):
    return dt.datetime.fromisoformat(c["end"]) + dt.timedelta(hours=hours)


def split(days):
    """8 h candles with the same closes as the days: flat inside a day."""
    return [{**d, "end": (dt.datetime.fromisoformat(d["end"]) - dt.timedelta(hours=h)).isoformat()} for d in days for h in (16, 8, 0)]


def series(closes, start="2024-01-01"):
    d0, out, prev = dt.date.fromisoformat(start), [], closes[0]
    for i, c in enumerate(closes):
        day = d0 + dt.timedelta(i)
        out.append(dict(day=day.isoformat(), end=(dt.datetime.combine(day, dt.time(), UTC) + dt.timedelta(1)).isoformat(), open=prev, high=max(prev, c) * 1.001, low=min(prev, c) * 0.999, close=c))
        prev = c
    return out


UP = [100 + i * 0.5 for i in range(450)]
DOWN = [400 - i * 0.5 for i in range(450)]


class Rules(unittest.TestCase):
    def test_uptrend_is_long_and_downtrend_is_not(self):
        self.assertTrue(strategy.wants_long(strategy.rules(series(UP))))
        self.assertFalse(strategy.wants_long(strategy.rules(series(DOWN))))

    def test_breakout_holds_until_the_25_day_low(self):
        drift = UP + [UP[-1] - 0.1 * i for i in range(1, 10)]
        self.assertTrue(strategy.rules(series(drift))["breakout"])
        self.assertFalse(strategy.rules(series(drift + [UP[-1] - 60]))["breakout"])

    def test_short_history_is_refused(self):
        with self.assertRaises(ValueError):
            strategy.rules(series(UP[:100]))


class Account(unittest.TestCase):
    def day(self, close, low=None, open_=None):
        return dict(day="2026-01-01", open=open_ or close, high=close, low=low or close, close=close)

    def test_round_trip_pays_both_fees(self):
        a = strategy.new_account()
        self.assertEqual(strategy.step(a, self.day(100), True), ["buy"])
        self.assertEqual(strategy.step(a, self.day(110), False), ["sell"])
        self.assertAlmostEqual(a["cash"], strategy.START_CASH * 1.1 * (1 - 0.0027) ** 2)

    def test_stop_fills_at_the_stop_then_waits_for_a_new_signal(self):
        a = strategy.new_account()
        strategy.step(a, self.day(100), True)
        self.assertEqual(strategy.step(a, self.day(90, low=80, open_=99), True), ["stop"])
        self.assertAlmostEqual(a["trades"][-1]["exit"], 85)
        self.assertEqual(strategy.step(a, self.day(95), True), [])
        self.assertEqual(strategy.step(a, self.day(80), False), [])
        self.assertEqual(strategy.step(a, self.day(100), True), ["buy"])

    def test_gap_below_the_stop_fills_at_the_open(self):
        a = strategy.new_account()
        strategy.step(a, self.day(100), True)
        strategy.step(a, self.day(75, low=70, open_=78), True)
        self.assertAlmostEqual(a["trades"][-1]["exit"], 78)


class Cross(unittest.TestCase):
    def bar(self, close, end):
        return dict(end=end + "T00:00:00+00:00", close=close)

    def test_new_account_waits_for_a_cross(self):
        a = cross.new_account()
        self.assertEqual(cross.step(a, self.bar(100, "2026-01-01"), {"side": -1, "crossed": False}), (None, False))
        self.assertIsNone(a["position"])

    def test_half_size_short_reverses_into_a_full_long(self):
        a, cost = cross.new_account(), 0.0027
        cross.step(a, self.bar(100, "2026-01-01"), {"side": -1, "crossed": True})
        base, stake = cross.START_CASH * (1 - cost / 2), cross.START_CASH / 2 * (1 - cost)
        self.assertAlmostEqual(cross.equity(a, 80, a["position"]["end"]), base + stake * 0.2)
        closed, opened = cross.step(a, self.bar(80, "2027-01-01"), {"side": 1, "crossed": True})
        value = base + stake * (0.2 - 0.0156 * 365 / 365.25 - 0.8 * cost)
        self.assertTrue(opened)
        self.assertAlmostEqual(closed["net_pct"], (value / cross.START_CASH - 1) * 100, 2)
        self.assertAlmostEqual(a["position"]["stake"], value * (1 - cost))
        self.assertAlmostEqual(cross.equity(a, 88, a["position"]["end"]), value * (1 - cost) * 1.1)

    def test_16h_bars_close_every_16_hours_and_join_two_candles(self):
        eights = split(series([100, 110, 90, 120, 130]))
        bars = cross.bars_16h(eights)
        ends = [dt.datetime.fromisoformat(b["end"]) for b in bars]
        self.assertTrue(all(b - a == dt.timedelta(hours=16) for a, b in zip(ends, ends[1:])))
        self.assertTrue(all(e.timestamp() % 57600 == 0 for e in ends))
        i = next(i for i, e in enumerate(eights) if e["end"] == bars[-1]["end"])
        self.assertEqual(bars[-1]["high"], max(eights[i]["high"], eights[i - 1]["high"]))
        self.assertEqual((bars[-1]["open"], bars[-1]["close"]), (eights[i - 1]["open"], eights[i]["close"]))

    def test_weekly_side_uses_finished_weeks_only(self):
        c = series(UP)
        self.assertEqual(cross.weekly_side(c), 1)
        while dt.date.fromisoformat(c[-1]["day"]).weekday() != 5:  # end on a Saturday
            c.pop()
        crash = c[:-5] + [{**x, "close": 1.0} for x in c[-5:]]  # Monday to Saturday stay out until Sunday
        self.assertEqual(cross.weekly_side(crash), 1)
        self.assertEqual(cross.weekly_side(series(DOWN)), -1)

    def test_running_account_gets_the_new_ones_and_keeps_its_own(self):
        c = series(DOWN)
        old = {"started": c[-1]["day"], "last_day": c[-1]["day"], "account": {**strategy.new_account(), "cash": 3000.0}}
        bars = cross.bars_16h(split(c))
        state, texts = bot.advance(old, c, bars, after(c[-1], 9))
        self.assertEqual(state["account"]["cash"], 3000.0)
        self.assertEqual([state["cross"][f]["cash"] for f in cross.FRAMES], [cross.START_CASH] * 2)
        self.assertEqual(texts[0], bot.LEGEND)
        self.assertEqual(len(texts), 2)
        self.assertIn("Добавлен счёт 4", texts[1])
        self.assertEqual(bot.advance(state, c, bars, after(c[-1], 9))[1], [])


def zigzag(points):
    """Closes on straight lines between (day, price) points."""
    out = []
    for (a, x), (b, y) in zip(points, points[1:]):
        out += [x + (y - x) * k / (b - a) for k in range(b - a)]
    return out + [points[-1][1]]


class Figures(unittest.TestCase):
    FLAT = [100 + (i % 2) * 0.01 for i in range(400)]
    TRIANGLE = zigzag([(0, 100), (12, 130), (26, 104), (40, 124), (54, 108), (64, 113)])

    def test_triangle_breaks_up_once_and_a_break_down_reverses_into_half_a_short(self):
        c = series(self.FLAT + self.TRIANGLE)
        f = figures.signal(c)["figure"]
        self.assertEqual(f["kind"], "triangle")
        self.assertTrue(f["lower"] < 113 < f["upper"])
        up = c + [{**c[-1], "day": "2099-01-01", "close": 122.0, "high": 122.5}]
        s = figures.signal(up)
        self.assertEqual((s["side"], s["kind"]), (1, "triangle"))
        self.assertAlmostEqual(s["stop"], 108 * 0.999)
        a, cost = cross.new_account(figures.START_CASH), 0.0027
        self.assertEqual(figures.step(a, up[-1], s), (None, True))
        self.assertEqual(figures.signal(up + [{**up[-1], "day": "2099-01-02", "close": 123.0}])["side"], 0)
        down = figures.signal(c + [{**c[-1], "day": "2099-01-01", "close": 100.0, "low": 99.0}])
        self.assertEqual(down["side"], -1)
        self.assertAlmostEqual(down["stop"], 124 * 1.001)
        closed, opened = figures.step(a, {**c[-1], "low": 109.0, "close": 109.5}, down)
        value = figures.START_CASH * 109.5 / 122 * (1 - cost) ** 2
        self.assertEqual((closed["reason"], opened, a["position"]["side"]), ("signal", True, -1))
        self.assertAlmostEqual(a["position"]["paid"], value)
        self.assertAlmostEqual(a["position"]["stake"], value / 2 * (1 - cost))

    def test_stop_fills_inside_the_day_or_at_the_open(self):
        end = "2026-01-02T00:00:00+00:00"
        for side, stop, open_, fill in ((1, 108.0, 120, 108), (1, 108.0, 100, 100), (-1, 130.0, 125, 130), (-1, 130.0, 135, 135)):
            a = cross.new_account(figures.START_CASH)
            figures.step(a, dict(day="2026-01-01", end=end, close=122.0), {"side": side, "stop": stop})
            closed, opened = figures.step(a, dict(day="2026-01-02", end=end, open=open_, low=95, high=140, close=101), {"side": 0})
            self.assertEqual((closed["exit"], closed["reason"], opened), (fill, "stop", False))
            self.assertIsNone(a["position"])

    def test_a_swing_is_unknown_until_enough_candles_have_passed(self):
        c = series(self.FLAT + zigzag([(0, 100), (12, 130), (30, 104)]))
        points = figures.swings(c)
        self.assertNotIn(412, [p[0] for p in points[412 + figures.SWING - 1]])
        self.assertIn(412, [p[0] for p in points[412 + figures.SWING]])

    def test_account_4_joins_a_running_bot_and_sends_its_signal(self):
        c = series(self.FLAT + self.TRIANGLE + [122.0])
        bars = cross.bars_16h(split(c))
        known = [b for b in bars if b["end"] <= c[-2]["end"]]
        old, _ = bot.advance(None, c[:-1], known, after(c[-2]))
        old["account"]["cash"] = 3000.0
        old["last_day"] = c[-2]["day"]
        del old["figures"]
        state, texts = bot.advance(old, c[:-1], known, after(c[-2]))
        self.assertEqual((state["account"]["cash"], texts[0]), (3000.0, bot.LEGEND))
        state, texts = bot.advance(state, c, bars, after(c[-1]))
        text = next(t for t in texts if "Счёт 4" in t)
        self.assertIn("ОТКРЫТЬ ЛОНГ", text)
        self.assertIn("треугольник", text)
        self.assertEqual(bot.advance(state, c, bars, after(c[-1]))[1], [])


class Monthly(unittest.TestCase):
    """Long, then short, then long again, so that accounts 1 to 3 trade within the reported months."""
    CLOSES = DOWN + [175 + 4 * i for i in range(40)] + [335 - 5 * i for i in range(45)] + [115 + 4 * i for i in range(40)]

    def live(self, stop_at=None, change=None):
        """Run the bot once a day from day 450 and return its state and all monthly reports."""
        c, state, reports = series(self.CLOSES), None, []
        bars = cross.bars_16h(split(c))
        for i in range(449, stop_at or len(c)):
            if change:
                change(state, c[i])
            state = json.loads(json.dumps(state))
            state, texts = bot.advance(state, c[:i + 1], [b for b in bars if b["end"] <= c[i]["end"]], after(c[i]) + dt.timedelta(minutes=30))
            reports += [t for t in texts if "Отчёт за месяц" in t or "не собрался" in t]
        return state, reports

    def test_report_comes_once_a_month_and_the_replay_agrees(self):
        state, reports = self.live()
        self.assertEqual([r.split("\n")[0] for r in reports], ["🗓 Отчёт за месяц: Март 2025 (с 25.03)"] + [f"🗓 Отчёт за месяц: {m} 2025" for m in ("Апрель", "Май", "Июнь", "Июль")][:len(reports) - 1])
        self.assertGreaterEqual(len(reports), 4)
        self.assertTrue(all("✅ Сверка" in r and len(r) < 4096 for r in reports))
        self.assertTrue(all(report.accounts(state)[n]["trades"] for n in (1, 2, 3)))
        self.assertIn("в среднем через 30 мин, самое позднее через 30 мин", "".join(reports))
        total = sum(report.values(state, series(self.CLOSES)[-1]).values())
        self.assertGreaterEqual(state["peak"], total)
        self.assertLess(state["worst"], 0)

    def test_a_changed_balance_is_reported(self):
        def change(state, c):
            if c["day"] == "2025-04-10":
                state["account"]["cash"] += 50
                if state["account"]["position"]:
                    state["account"]["position"]["units"] *= 1.05
        reports = self.live(change=change)[1]
        self.assertIn("⚠️ Сверка: счета 1 расходятся", reports[1])
        self.assertIn("✅ Сверка", reports[2])  # the next month starts from a new snapshot

    def test_catching_up_gives_the_same_accounts_as_daily_runs(self):
        c = series(self.CLOSES)
        bars, now = cross.bars_16h(split(c)), after(c[-1])
        first, _ = bot.advance(None, c[:450], [b for b in bars if b["end"] <= c[449]["end"]], now)
        late, texts = bot.advance(first, c, bars, now)
        daily, reports = self.live()
        self.assertEqual(report.accounts(late), report.accounts(daily))
        self.assertEqual((late["peak"], late["worst"]), (daily["peak"], daily["worst"]))
        self.assertEqual(sum("✅ Сверка" in t for t in texts), len(reports))

    def test_a_broken_report_does_not_stop_signals(self):
        with mock.patch.object(report, "text", side_effect=KeyError("x")):
            state, reports = self.live(stop_at=470)
        self.assertEqual(len(reports), 1)
        self.assertIn("сигналы работают", reports[0])
        self.assertEqual(state["month"]["after"], "2025-03-31")

    def test_drawdown_alarm_and_plan(self):
        state, _ = self.live(stop_at=470)
        c = series(self.CLOSES)[:470]
        names = dict.fromkeys(range(1, 5), "x")
        self.assertNotIn("Пора остановиться", report.text(state, c, [], names))
        state["worst"] = -36.0
        self.assertIn("Пора остановиться", report.text(state, c, [], names))
        state["signals"] = [{}] * 7
        self.assertIn("7 из 8", report.plan_line(state, "2027-03-31"))
        state["signals"] = [{}] * 8
        self.assertIn("Можно решать", report.plan_line(state, "2027-03-31"))


class Run(unittest.TestCase):
    def test_missed_days_are_caught_up_once_and_marked_late(self):
        c = series(DOWN + [DOWN[-1] + 4 * i for i in range(1, 80)])
        bars = cross.bars_16h(split(c))
        known = [b for b in bars if b["end"] <= c[449]["end"]]
        state, texts = bot.advance(None, c[:450], known, after(c[449]))
        self.assertEqual(len(texts), 2)
        state, texts = bot.advance(state, c, bars, after(c[-1]))
        buys = [t for t in texts if "КУПИТЬ" in t]
        self.assertEqual(len(buys), 1)
        self.assertIn("опоздал", buys[0])
        longs = [t for t in texts if "ОТКРЫТЬ ЛОНГ" in t]
        self.assertEqual(sorted(t.split(":")[0] for t in longs), ["🟢 Счёт 2 (EMA15×50, 24 ч)", "🟢 Счёт 3 (EMA15×50, 16 ч)"])
        self.assertTrue(all("опоздал" in t for t in longs))
        self.assertEqual(bot.advance(state, c, bars, after(c[-1]))[1], [])

    def test_16h_signal_arrives_between_daily_closes(self):
        c = series(DOWN)
        eights = split(c)
        state, _ = bot.advance(None, c, cross.bars_16h(eights), after(c[-1]))
        t0, more = dt.datetime.fromisoformat(c[-1]["end"]), []
        for k in range(1, 7):
            more.append({**eights[-1], "end": (t0 + dt.timedelta(hours=8 * k)).isoformat(), "close": 5000.0})
        bars = [b for b in cross.bars_16h(eights + more[:2]) if b["end"] <= more[1]["end"]]
        state, texts = bot.advance(state, c, bars, after(bars[-1]))
        self.assertEqual(len(texts), 1)
        self.assertIn("Счёт 3 (EMA15×50, 16 ч): ОТКРЫТЬ ЛОНГ", texts[0])
        self.assertNotIn("опоздал", texts[0])
        self.assertIsNone(state["cross"]["24h"]["position"])

    def test_unfinished_candle_is_dropped_and_gaps_are_refused(self):
        rows = lambda skip: str([[int(dt.datetime(2026, 1, d, tzinfo=UTC).timestamp() * 1000), "1", "1", "1", "1"]
                                 for d in range(1, 6) if d != skip]).replace("'", '"').encode()
        with mock.patch.object(bot, "get", return_value=rows(None)):
            self.assertEqual(bot.finished_candles(dt.datetime(2026, 1, 5, 23, tzinfo=UTC))[-1]["day"], "2026-01-04")
        with mock.patch.object(bot, "get", return_value=rows(3)), self.assertRaises(ValueError):
            bot.finished_candles(dt.datetime(2026, 1, 6, tzinfo=UTC))

    def test_legend_is_pinned_and_a_refused_pin_does_not_stop_the_run(self):
        import tempfile
        from pathlib import Path
        calls = []

        def telegram(method, **params):
            calls.append((method, params.get("message_id")))
            if method == "pinChatMessage":
                raise SystemExit("refused")
            return {"message_id": len(calls)}

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
            with mock.patch.dict("os.environ", env), mock.patch.object(bot, "telegram", telegram), mock.patch.object(bot.time, "sleep"), \
                    mock.patch.object(bot, "finished_candles", side_effect=lambda now, i="1d", h=24: series(UP) if h == 24 else split(series(UP))):
                bot.main([str(p)])
            self.assertTrue(p.exists())
        # buy signal, legend, its pin, status
        self.assertEqual(calls, [("sendMessage", None), ("sendMessage", None), ("pinChatMessage", 2), ("sendMessage", None)])

    def test_failed_delivery_keeps_the_old_state(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
            with mock.patch.dict("os.environ", env), mock.patch.object(bot, "finished_candles", side_effect=lambda now, i="1d", h=24: series(UP) if h == 24 else split(series(UP))), \
                    mock.patch.object(bot, "telegram", side_effect=SystemExit("refused")), self.assertRaises(SystemExit):
                bot.main([str(p)])
            self.assertFalse(p.exists())


if __name__ == "__main__":
    unittest.main()

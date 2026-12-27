"""python3 -m unittest discover signals"""
import datetime as dt
import unittest
from unittest import mock

import bot
import strategy


def series(closes, start="2024-01-01"):
    d0, out, prev = dt.date.fromisoformat(start), [], closes[0]
    for i, c in enumerate(closes):
        out.append(dict(day=(d0 + dt.timedelta(i)).isoformat(), open=prev, high=max(prev, c) * 1.001, low=min(prev, c) * 0.999, close=c))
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


class Run(unittest.TestCase):
    def test_missed_days_are_caught_up_once_and_marked_late(self):
        c = series(DOWN + [DOWN[-1] + 4 * i for i in range(1, 80)])
        state, texts = bot.advance(None, c[:450], dt.date.fromisoformat(c[450]["day"]))
        self.assertEqual(len(texts), 1)
        last = dt.date.fromisoformat(c[-1]["day"]) + dt.timedelta(1)
        state, texts = bot.advance(state, c, last)
        buys = [t for t in texts if "КУПИТЬ" in t]
        self.assertEqual(len(buys), 1)
        self.assertIn("опоздал", buys[0])
        self.assertEqual(bot.advance(state, c, last)[1], [])

    def test_unfinished_candle_is_dropped_and_gaps_are_refused(self):
        rows = lambda skip: str([[int(dt.datetime(2026, 1, d, tzinfo=dt.timezone.utc).timestamp() * 1000), "1", "1", "1", "1"]
                                 for d in range(1, 6) if d != skip]).replace("'", '"').encode()
        with mock.patch.object(bot, "get", return_value=rows(None)):
            self.assertEqual(bot.finished_candles(dt.date(2026, 1, 5))[-1]["day"], "2026-01-04")
        with mock.patch.object(bot, "get", return_value=rows(3)), self.assertRaises(ValueError):
            bot.finished_candles(dt.date(2026, 1, 6))

    def test_failed_delivery_keeps_the_old_state(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "state.json"
            env = {"TELEGRAM_BOT_TOKEN": "x", "TELEGRAM_CHAT_ID": "1"}
            with mock.patch.dict("os.environ", env), mock.patch.object(bot, "finished_candles", return_value=series(UP)), \
                    mock.patch.object(bot, "telegram", side_effect=SystemExit("refused")), self.assertRaises(SystemExit):
                bot.main([str(p)])
            self.assertFalse(p.exists())


if __name__ == "__main__":
    unittest.main()

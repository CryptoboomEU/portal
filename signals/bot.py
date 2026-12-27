"""Runs after each 8-hour close: read finished candles, update the paper accounts, send Telegram messages on changes,
a summary on Mondays and a report after the last day of each month.

    bot.py STATE.json     normal run; needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
    bot.py --dry-run      print today's status, send and save nothing
    bot.py --chat-id      reply to everyone who wrote to the bot today with their chat number

The bot has no exchange keys and cannot trade.
"""
import csv
import datetime as dt
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import cross
import figures
import report
import strategy

SYMBOL = "BTCUSDC"
API = f"https://data-api.binance.vision/api/v3/klines?symbol={SYMBOL}&limit=1000&interval="
ARCHIVE = "https://data.binance.vision/data/spot"


def get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.read()


def candle(row, hours):
    ms = int(row[0])
    ms = ms // 1000 if ms > 10**14 else ms  # archives since 2025 use microseconds
    start = dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc)
    return dict(day=start.date().isoformat(), end=(start + dt.timedelta(hours=hours)).isoformat(),
                open=float(row[1]), high=float(row[2]), low=float(row[3]), close=float(row[4]))


def from_archive(today, interval, hours):
    """Same candles from Binance's download site, which lags by some hours."""
    def rows(kind, stamp):
        try:
            z = zipfile.ZipFile(io.BytesIO(get(f"{ARCHIVE}/{kind}/klines/{SYMBOL}/{interval}/{SYMBOL}-{interval}-{stamp}.zip")))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            raise
        text = io.TextIOWrapper(z.open(z.namelist()[0]))
        return [candle(r, hours) for r in csv.reader(text) if r and r[0].isdigit()]

    out, month = [], dt.date(today.year - 2, today.month, 1)
    while month < today.replace(day=1):
        part = rows("monthly", month.strftime("%Y-%m"))
        if not part:  # a month just ended and its archive is not out yet
            part = [c for d in range(31) if (month + dt.timedelta(d)).month == month.month
                    for c in rows("daily", (month + dt.timedelta(d)).isoformat())]
        out += part
        month = (month + dt.timedelta(32)).replace(day=1)
    for d in range(1, today.day):
        out += rows("daily", today.replace(day=d).isoformat())
    return out


def finished_candles(now, interval="1d", hours=24):
    try:
        out = [candle(r, hours) for r in json.loads(get(API + interval))]
    except (OSError, ValueError) as e:
        print("live API unavailable, using the archive:", e)
        out = from_archive(now.date(), interval, hours)
    ends = [dt.datetime.fromisoformat(c["end"]) for c in out]
    out = [c for c, e in zip(out, ends) if e <= now]
    gaps = [str(b) for a, b in zip(ends, ends[1:]) if b - a != dt.timedelta(hours=hours)]
    if gaps:
        raise ValueError(f"missing {interval} candles before {gaps}")
    return out


def pin(message_id):
    """Keep the legend at the top of the chat. Not worth losing signals over, so a refusal is only printed."""
    try:
        telegram("pinChatMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"].strip(), message_id=message_id, disable_notification=True)
    except (SystemExit, OSError) as e:
        print("legend not pinned:", e)


def telegram(method, **params):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN'].strip()}/{method}"
    req = urllib.request.Request(url, json.dumps(params).encode(), {"Content-Type": "application/json"})
    try:
        return json.loads(get(req))["result"]
    except urllib.error.HTTPError as e:  # the URL holds the token, so report only Telegram's own words
        raise SystemExit(f"Telegram refused {method}: {json.loads(e.read()).get('description')}") from None


def pct(x):
    return f"{x:+.1f}%".replace(".", ",").replace("-", "−")


def describe(candle, r):
    mark = lambda ok: "✅" if ok else "❌"
    return (f"{mark(r['above_sma'])} Цена выше SMA100 ({usd(r['sma'])})\n"
            f"{mark(r['ema_cross'])} EMA20 ({usd(r['ema_fast'])}) выше EMA100 ({usd(r['ema_slow'])})\n"
            f"{mark(r['breakout'])} Пробой максимума 50 дней в силе")


TREND = "Счёт 1 (тренд 2 из 3)"
CROSS = {f: f"Счёт {n} (EMA{cross.FAST}×{cross.SLOW}, {f[:2]} ч)" for n, f in enumerate(cross.FRAMES, 2)}
FIGURES = "Счёт 4 (пробой фигур)"
KIND = {"rising": "канал вверх", "falling": "канал вниз", "triangle": "треугольник", "widening": "расширение, не торгуется"}
SIDE = {1: "лонг", -1: "шорт"}


def usd(x):
    return f"{x:,.0f}".replace(",", " ")


LEGEND = f"""📋 Легенда: какой счёт на каких настройках

Счёт 1: тренд 2 из 3
• График: 1 день, только лонг
• В BTC, когда верны хотя бы 2 условия: цена выше SMA{strategy.SMA_LEN}; EMA{strategy.EMA_FAST} выше EMA{strategy.EMA_SLOW}; пробой максимума {strategy.BREAK_IN} дней (действует до закрытия ниже минимума {strategy.BREAK_OUT} дней)
• Иначе в USDC. Аварийный стоп −{strategy.STOP:.0%}
• Старт: {usd(strategy.START_CASH)} USDC

""" + "\n\n".join(f"""Счёт {n}: EMA{cross.FAST}×{cross.SLOW} на {f[:2]} часах
• Свеча: {f[:2]} ч, лонг и шорт
• EMA{cross.FAST} пересекла EMA{cross.SLOW} вверх: лонг на весь счёт. Вниз: шорт на половину счёта
• Стопа нет, выход по обратному пересечению
• Старт: {usd(cross.START_CASH)} USDC""" for n, f in enumerate(cross.FRAMES, 2)) + f"""

Счёт 4: пробой каналов и треугольников
• График: 1 день, лонг и шорт
• Две линии по двум последним максимумам и двум минимумам. Экстремум: {figures.SWING} свечей с каждой стороны
• Закрытие выше верхней линии: лонг на весь счёт. Ниже нижней: шорт на половину счёта
• Стоп за последним минимумом (лонг) или максимумом (шорт)
• Старт: {usd(figures.START_CASH)} USDC""" + """

Недельный тренд EMA20×50 показан для справки и на сделки не влияет. Все счета учебные, без денег."""


def balance(value, start=strategy.START_CASH):
    return f"Учебный счёт: {usd(value)} USDC (старт {usd(start)})"


def moment(end):
    return dt.datetime.fromisoformat(end).strftime("%Y-%m-%d %H:%M")


def late_note(c, today):
    late = (today - dt.date.fromisoformat(c["day"])).days - 1
    return f"\n⚠️ Сигнал опоздал на {late} дн., цена могла уйти." if late > 0 else ""


def footer(c):
    return f"Свеча {c['day']} (UTC). Проверка без денег."


def trend_message(event, account, c, r, today):
    if event == "buy":
        p = account["position"]
        text = f"🟢 {TREND}: КУПИТЬ BTC/USDC\nЦена закрытия: {usd(p['price'])}\nАварийный стоп: {usd(p['stop'])} (−15%)"
    else:
        t = account["trades"][-1]
        head = f"🔴 {TREND}: ВЫЙТИ В USDC" if event == "sell" else f"🛑 {TREND}: СРАБОТАЛ СТОП, позиция в USDC"
        text = f"{head}\nЦена: {usd(t['exit'])}\nСделка с {t['entry_day']}: {pct(t['net_pct'])} после комиссий"
    return f"{text}{late_note(c, today)}\n\n{describe(c, r)}\n\n{balance(strategy.equity(account, c['close']))}\n{footer(c)}"


def figures_message(account, closed, opened, c, s, today):
    p, done = account["position"], ""
    if closed:
        done = f"{SIDE[closed['side']]} с {closed['entry_day']}: {pct(closed['net_pct'])} на счёт после комиссий"
    if opened:
        up = p["side"] > 0
        text = (f"{'🟢' if up else '🔴'} {FIGURES}: ОТКРЫТЬ {SIDE[p['side']].upper()} BTC/USDC\nЦена закрытия: {usd(p['price'])}\n"
                f"Размер: {usd(p['stake'])} USDC ({'весь счёт' if figures.SIZE[p['side']] == 1 else 'половина счёта'})\n"
                f"Фигура: {KIND[s['kind']]}, пробита {'верхняя' if up else 'нижняя'} линия {usd(s['level'])}\n"
                f"Стоп: {usd(p['stop'])} ({pct((p['stop'] / p['price'] - 1) * 100)} от входа)")
        if closed:
            text += f"\n{'Сначала сработал стоп,' if closed['reason'] == 'stop' else 'Сначала закрыть'} {done}"
    else:
        text = f"🛑 {FIGURES}: СРАБОТАЛ СТОП, позиция в USDC\nЦена: {usd(closed['exit'])}\nЗакрыт {done}"
    return f"{text}{late_note(c, today)}\n\n{balance(cross.equity(account, c['close'], c['end']), figures.START_CASH)}\n{footer(c)}"


def week_line(week, side):
    trend = "вверх" if week > 0 else "вниз"
    return f"Недельный тренд EMA20×50: {trend}, {f'за {SIDE[side]}' if week == side else f'против {SIDE[side]}а'}"


def averages(x):
    return f"EMA{cross.FAST} {usd(x['fast'])}, EMA{cross.SLOW} {usd(x['slow'])}"


def cross_message(frame, account, closed, c, x, week, now):
    p = account["position"]
    size = "весь счёт" if cross.SIZE[p["side"]] == 1 else "половина счёта"
    text = (f"{'🟢' if p['side'] > 0 else '🔴'} {CROSS[frame]}: ОТКРЫТЬ {SIDE[p['side']].upper()} BTC/USDC\n"
            f"Цена закрытия: {usd(p['price'])}\nРазмер: {usd(p['stake'])} USDC ({size})")
    if closed:
        text += f"\nСначала закрыть {SIDE[closed['side']]} с {closed['entry_end'][:10]}: {pct(closed['net_pct'])} на счёт после комиссий"
    late = int((now - dt.datetime.fromisoformat(c["end"])).total_seconds() // 3600)
    if late >= 3:
        text += f"\n⚠️ Сигнал опоздал на {late} ч, цена могла уйти."
    return (f"{text}\n\n{averages(x)}\n{week_line(week, x['side'])}\n{balance(cross.equity(account, c['close'], c['end']), cross.START_CASH)}\n"
            f"Свеча закрылась {moment(c['end'])} (UTC). Проверка без денег.")


def trend_status(account, c, r):
    p = account["position"]
    where = (f"в BTC с {p['day']} по {usd(p['price'])}, стоп {usd(p['stop'])}, сейчас {pct((c['close'] / p['price'] - 1) * 100)}"
             if p else "в USDC, ждём сигнала")
    return f"{TREND}\nПозиция: {where}\n{describe(c, r)}\n{balance(strategy.equity(account, c['close']))}"


def cross_status(frame, account, c, x):
    p = account["position"]
    where = (f"{SIDE[p['side']]} с {p['end'][:10]} по {usd(p['price'])}, цена с тех пор {pct((c['close'] / p['price'] - 1) * 100)}"
             if p else f"нет, ждём пересечения (на графике сейчас {SIDE[x['side']]})")
    return f"{CROSS[frame]}\nПозиция: {where}\n{averages(x)}\n{balance(cross.equity(account, c['close'], c['end']), cross.START_CASH)}"


def figures_status(account, c, s):
    p, f = account["position"], s["figure"]
    where = (f"{SIDE[p['side']]} с {p['day']} по {usd(p['price'])}, стоп {usd(p['stop'])}, цена с тех пор {pct((c['close'] / p['price'] - 1) * 100)}"
             if p else "нет, ждём пробоя")
    now = f"{KIND[f['kind']]}, линии {usd(f['lower'])} и {usd(f['upper'])}" if f else "сейчас нет"
    return f"{FIGURES}\nПозиция: {where}\nФигура: {now}\n{balance(cross.equity(account, c['close'], c['end']), figures.START_CASH)}"


def status(title, state, days, bars, week):
    c, last = days[-1], {"24h": days, "16h": bars}
    parts = [cross_status(f, state["cross"][f], last[f][-1], cross.signal(last[f])) for f in cross.FRAMES]
    parts.append(figures_status(state["figures"], c, figures.signal(days)))
    trend = "вверх" if week > 0 else "вниз"
    return (f"{title}\nBTC: {usd(c['close'])}\n\n{trend_status(state['account'], c, strategy.rules(days))}\n\n"
            + "\n\n".join(parts) + f"\n\nНедельный тренд EMA20×50: {trend}\n{footer(c)}")


def new_cross():
    return {f: cross.new_account() for f in cross.FRAMES}


def new_state(days, bars):
    return {"started": days[-1]["day"], "last_day": days[-2]["day"], "account": strategy.new_account(),
            "cross": new_cross(), "last_16h": bars[-1]["end"], "figures": cross.new_account(figures.START_CASH)}


def month_report(state, days, bars):
    try:
        return report.text(state, days, bars, {1: TREND, **{n: CROSS[f] for n, f in enumerate(cross.FRAMES, 2)}, 4: FIGURES})
    except Exception as e:  # a broken report must not hold back the signals
        print("monthly report failed:", repr(e))
        return "⚠️ Месячный отчёт не собрался, сигналы работают как обычно. Покажи это сообщение Claude."


def live_price():
    """Price at the moment of sending, only for the report: without it the signals still go out."""
    try:
        return float(json.loads(get(API.split("klines")[0] + f"ticker/price?symbol={SYMBOL}"))["price"])
    except (OSError, ValueError, KeyError) as e:
        print("no live price:", e)
        return None


def advance(state, days, bars, now):
    """Process every finished bar the accounts have not seen. Returns the messages to send."""
    out, hello = [], None
    if state is None:
        state, hello = new_state(days, bars), "👋 Бот запущен. Напишу при смене позиции и по понедельникам."
    if "cross" not in state:  # an account that started before the second system existed
        state.update(cross=new_cross(), last_16h=bars[-1]["end"])
        hello = "➕ Добавлены счета 2 и 3"
    if "figures" not in state:
        state["figures"] = cross.new_account(figures.START_CASH)
        hello = "➕ Добавлен счёт 4: пробой каналов и треугольников"
    if days[0]["day"] > state["last_day"] or bars[0]["end"] > state["last_16h"]:
        raise ValueError("the bot was off for longer than the candle history")

    state.setdefault("signals", [])
    if "month" not in state:
        state["month"] = report.snapshot(state, next(c for c in days if c["day"] == state["last_day"]))

    def note(n, c, price=None):
        """For the monthly report: when a signal was sent. No price for a stop, which fills inside the day."""
        state["signals"].append({"account": n, "end": c["end"], "sent": now.isoformat(), "price": price})

    def cross_step(frame, history, week):
        c, x, account = history[-1], cross.signal(history), state["cross"][frame]
        closed, opened = cross.step(account, c, x)
        if opened:
            note(2 + cross.FRAMES.index(frame), c, c["close"])
            out.append(cross_message(frame, account, closed, c, x, week, now))

    def bar_step(i):
        b = bars[i]
        cross_step("16h", bars[:i + 1], cross.weekly_side([d for d in days if d["end"] <= b["end"]]))
        state["last_16h"] = b["end"]

    def day_step(i):
        c, seen = days[i], days[:i + 1]
        r, week = strategy.rules(seen), cross.weekly_side(seen)
        for e in strategy.step(state["account"], c, strategy.wants_long(r)):
            note(1, c, None if e == "stop" else c["close"])
            out.append(trend_message(e, state["account"], c, r, now.date()))
        cross_step("24h", seen, week)
        s = figures.signal(seen)
        closed, opened = figures.step(state["figures"], c, s)
        if closed or opened:
            note(4, c, c["close"] if opened else None)
            out.append(figures_message(state["figures"], closed, opened, c, s, now.date()))
        state["last_day"] = c["day"]
        report.track(state, c)
        if dt.date.fromisoformat(c["day"]).weekday() == 6 and not hello:
            out.append(status("📅 Итоги недели", state, seen, bars, week))
        if report.is_month_end(c["day"]):
            out.append(month_report(state, seen, [b for b in bars if b["end"] <= c["end"]]))
            state["month"] = report.snapshot(state, c)

    # in order of time, so that the daily total never includes a later 16 h trade
    new = [(b["end"], 0, bar_step, i) for i, b in enumerate(bars) if b["end"] > state["last_16h"]]
    new += [(c["end"], 1, day_step, i) for i, c in enumerate(days) if c["day"] > state["last_day"]]
    for _, _, step, i in sorted(new, key=lambda x: x[:2]):
        step(i)
    if hello:
        out.append(LEGEND)
        out.append(status(hello, state, days, bars, cross.weekly_side(days)))
    return state, out


def send_chat_ids():
    chats = {u["message"]["chat"]["id"] for u in telegram("getUpdates") if "message" in u}
    for chat in chats:
        telegram("sendMessage", chat_id=chat, text=f"Ваш TELEGRAM_CHAT_ID: {chat}")
    print("replied to", len(chats), "chats")


def main(args):
    if args == ["--chat-id"]:
        return send_chat_ids()
    now = dt.datetime.now(dt.timezone.utc)
    load = lambda: (finished_candles(now), cross.bars_16h(finished_candles(now, "8h", 8)))
    if args == ["--dry-run"]:
        days, bars = load()
        print(LEGEND, end="\n\n")
        return print(status("Пробный запуск", new_state(days, bars), days, bars, cross.weekly_side(days)))
    if not (os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
        return print("Telegram is not set up yet, nothing to do")
    path = Path(args[0])
    state = json.loads(path.read_text()) if path.exists() else None
    seconds = int(now.timestamp()) // 57600 * 57600  # the last 16 h close
    bar = dt.datetime.fromtimestamp(seconds, dt.timezone.utc).isoformat()
    if state and "cross" in state and "figures" in state and state["last_day"] >= (now.date() - dt.timedelta(1)).isoformat() and state["last_16h"] >= bar:
        return print("already done")
    state, texts = advance(state, *load(), now)
    fresh = [s for s in state["signals"] if s["sent"] == now.isoformat() and s["price"]]
    if fresh:
        price = live_price()
        for s in fresh:
            s["live"] = price
    for t in texts:  # sent before saving: a failure means a repeat, never a lost signal
        sent = telegram("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"].strip(), text=t)
        if t == LEGEND:
            pin(sent["message_id"])
        time.sleep(1)
    path.write_text(json.dumps(state, indent=1))
    print("processed up to", state["last_day"], "and", state["last_16h"], "messages:", len(texts))


if __name__ == "__main__":
    main(sys.argv[1:])

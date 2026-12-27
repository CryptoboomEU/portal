"""Daily run: read finished candles, update the paper accounts, send Telegram messages on changes.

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
import strategy

SYMBOL = "BTCUSDC"
API = f"https://data-api.binance.vision/api/v3/klines?symbol={SYMBOL}&interval=1d&limit=1000"
ARCHIVE = "https://data.binance.vision/data/spot"


def get(url):
    with urllib.request.urlopen(url, timeout=30) as r:
        return r.read()


def candle(row):
    ms = int(row[0])
    ms = ms // 1000 if ms > 10**14 else ms  # archives since 2025 use microseconds
    day = dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date().isoformat()
    return dict(day=day, open=float(row[1]), high=float(row[2]), low=float(row[3]), close=float(row[4]))


def from_archive(today):
    """Same candles from Binance's download site, which lags by some hours."""
    def rows(kind, stamp):
        try:
            z = zipfile.ZipFile(io.BytesIO(get(f"{ARCHIVE}/{kind}/klines/{SYMBOL}/1d/{SYMBOL}-1d-{stamp}.zip")))
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            raise
        text = io.TextIOWrapper(z.open(z.namelist()[0]))
        return [candle(r) for r in csv.reader(text) if r and r[0].isdigit()]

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


def finished_candles(today):
    try:
        out = [candle(r) for r in json.loads(get(API))]
    except (OSError, ValueError) as e:
        print("live API unavailable, using the archive:", e)
        out = from_archive(today)
    out = [c for c in out if c["day"] < today.isoformat()]
    days = [dt.date.fromisoformat(c["day"]) for c in out]
    gaps = [str(b) for a, b in zip(days, days[1:]) if (b - a).days != 1]
    if gaps:
        raise ValueError(f"missing days before {gaps}")
    return out


def telegram(method, **params):
    url = f"https://api.telegram.org/bot{os.environ['TELEGRAM_BOT_TOKEN'].strip()}/{method}"
    req = urllib.request.Request(url, json.dumps(params).encode(), {"Content-Type": "application/json"})
    try:
        return json.loads(get(req))["result"]
    except urllib.error.HTTPError as e:  # the URL holds the token, so report only Telegram's own words
        raise SystemExit(f"Telegram refused {method}: {json.loads(e.read()).get('description')}") from None


def usd(x):
    return f"{x:,.0f}".replace(",", " ")


def pct(x):
    return f"{x:+.1f}%".replace(".", ",").replace("-", "−")


def describe(candle, r):
    mark = lambda ok: "✅" if ok else "❌"
    return (f"{mark(r['above_sma'])} Цена выше SMA100 ({usd(r['sma'])})\n"
            f"{mark(r['ema_cross'])} EMA20 ({usd(r['ema_fast'])}) выше EMA100 ({usd(r['ema_slow'])})\n"
            f"{mark(r['breakout'])} Пробой максимума 50 дней в силе")


TREND, CROSS = "Тренд 2 из 3", f"EMA{cross.FAST}×{cross.SLOW}"
SIDE = {1: "лонг", -1: "шорт"}


def balance(value):
    return f"Учебный счёт: {usd(value)} USDC (старт {usd(strategy.START_CASH)})"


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


def week_line(x, side):
    trend = "вверх" if x["week"] > 0 else "вниз"
    return f"Недельный тренд EMA20×50: {trend}, {f'за {SIDE[side]}' if x['week'] == side else f'против {SIDE[side]}а'}"


def cross_message(account, closed, c, x, today):
    p = account["position"]
    text = f"{'🟢' if p['side'] > 0 else '🔴'} {CROSS}: ОТКРЫТЬ {SIDE[p['side']].upper()} BTC/USDC\nЦена закрытия: {usd(p['price'])}"
    if closed:
        text += f"\nСначала закрыть {SIDE[closed['side']]} с {closed['entry_day']}: {pct(closed['net_pct'])} после комиссий"
    return (f"{text}{late_note(c, today)}\n\nEMA{cross.FAST} {usd(x['fast'])}, EMA{cross.SLOW} {usd(x['slow'])}\n{week_line(x, x['side'])}\n"
            f"{balance(cross.equity(account, c['close'], c['day']))}\n{footer(c)}")


def trend_status(account, c, r):
    p = account["position"]
    where = (f"в BTC с {p['day']} по {usd(p['price'])}, стоп {usd(p['stop'])}, сейчас {pct((c['close'] / p['price'] - 1) * 100)}"
             if p else "в USDC, ждём сигнала")
    return f"1️⃣ {TREND}\nПозиция: {where}\n{describe(c, r)}\n{balance(strategy.equity(account, c['close']))}"


def cross_status(account, c, x):
    p = account["position"]
    where = (f"{SIDE[p['side']]} с {p['day']} по {usd(p['price'])}, сейчас {pct(p['side'] * (c['close'] / p['price'] - 1) * 100)}"
             if p else f"нет, ждём пересечения (на графике сейчас {SIDE[x['side']]})")
    return (f"2️⃣ {CROSS}, лонг и шорт\nПозиция: {where}\nEMA{cross.FAST} {usd(x['fast'])}, EMA{cross.SLOW} {usd(x['slow'])}\n{week_line(x, x['side'])}\n"
            f"{balance(cross.equity(account, c['close'], c['day']))}")


def status(title, state, c, r, x):
    return (f"{title}\nBTC: {usd(c['close'])}\n\n{trend_status(state['account'], c, r)}\n\n"
            f"{cross_status(state['cross'], c, x)}\n\n{footer(c)}")


def new_state(candles):
    return {"started": candles[-1]["day"], "last_day": candles[-2]["day"], "account": strategy.new_account()}


def advance(state, candles, today):
    """Process every finished day the accounts have not seen. Returns the messages to send."""
    out, hello = [], None
    if state is None:
        state, hello = new_state(candles), "👋 Бот запущен. Напишу при смене позиции и по понедельникам."
    if "cross" not in state:  # an account that started before the second system existed
        state["cross"] = cross.new_account()
        hello = hello or f"➕ Добавлен второй учебный счёт: {CROSS}, лонг и шорт"
    if candles[0]["day"] > state["last_day"]:
        raise ValueError("the bot was off for longer than the candle history")
    for i, c in enumerate(candles):
        if c["day"] <= state["last_day"]:
            continue
        r, x = strategy.rules(candles[:i + 1]), cross.signal(candles[:i + 1])
        for e in strategy.step(state["account"], c, strategy.wants_long(r)):
            out.append(trend_message(e, state["account"], c, r, today))
        closed, opened = cross.step(state["cross"], c, x)
        if opened:
            out.append(cross_message(state["cross"], closed, c, x, today))
        state["last_day"] = c["day"]
        sunday = dt.date.fromisoformat(c["day"]).weekday() == 6
        if hello or sunday:
            out.append(status(hello or "📅 Итоги недели", state, c, r, x))
            hello = None
    return state, out


def send_chat_ids():
    chats = {u["message"]["chat"]["id"] for u in telegram("getUpdates") if "message" in u}
    for chat in chats:
        telegram("sendMessage", chat_id=chat, text=f"Ваш TELEGRAM_CHAT_ID: {chat}")
    print("replied to", len(chats), "chats")


def main(args):
    if args == ["--chat-id"]:
        return send_chat_ids()
    today = dt.datetime.now(dt.timezone.utc).date()
    if args == ["--dry-run"]:
        candles = finished_candles(today)
        state = {**new_state(candles), "cross": cross.new_account()}
        return print(status("Пробный запуск", state, candles[-1], strategy.rules(candles), cross.signal(candles)))
    if not (os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID")):
        return print("Telegram is not set up yet, nothing to do")
    path = Path(args[0])
    state = json.loads(path.read_text()) if path.exists() else None
    yesterday = (today - dt.timedelta(1)).isoformat()
    if state and state["last_day"] >= yesterday:
        return print("already done for", yesterday)
    candles = finished_candles(today)
    if state and candles[-1]["day"] <= state["last_day"]:
        return print("no new candle yet")
    state, texts = advance(state, candles, today)
    for t in texts:  # sent before saving: a failure means a repeat, never a lost signal
        telegram("sendMessage", chat_id=os.environ["TELEGRAM_CHAT_ID"].strip(), text=t)
        time.sleep(1)
    path.write_text(json.dumps(state, indent=1))
    print("processed up to", state["last_day"], "messages:", len(texts))


if __name__ == "__main__":
    main(sys.argv[1:])

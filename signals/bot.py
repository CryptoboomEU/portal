"""Daily run: read finished candles, update the paper account, send Telegram messages on changes.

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


def account_line(account, price):
    return f"Учебный счёт: {usd(strategy.equity(account, price))} USDC (старт {usd(strategy.START_CASH)})"


def message(event, account, c, r, today):
    day = dt.date.fromisoformat(c["day"])
    if event == "buy":
        p = account["position"]
        text = f"🟢 КУПИТЬ BTC/USDC\nЦена закрытия: {usd(p['price'])}\nАварийный стоп: {usd(p['stop'])} (−15%)"
    else:
        t = account["trades"][-1]
        head = "🔴 ВЫЙТИ В USDC" if event == "sell" else "🛑 СРАБОТАЛ СТОП, позиция в USDC"
        text = f"{head}\nЦена: {usd(t['exit'])}\nСделка с {t['entry_day']}: {pct(t['net_pct'])} после комиссий"
    late = (today - day).days - 1
    if late > 0:
        text += f"\n⚠️ Сигнал опоздал на {late} дн., цена могла уйти."
    return f"{text}\n\n{describe(c, r)}\n\n{account_line(account, c['close'])}\nСвеча {c['day']} (UTC). Проверка без денег."


def status(title, account, c, r):
    p = account["position"]
    where = (f"в BTC с {p['day']} по {usd(p['price'])}, стоп {usd(p['stop'])}, сейчас {pct((c['close'] / p['price'] - 1) * 100)}"
             if p else "в USDC, ждём сигнала")
    return (f"{title}\nBTC: {usd(c['close'])}\nПозиция: {where}\n\n{describe(c, r)}\n\n"
            f"{account_line(account, c['close'])}\nСвеча {c['day']} (UTC). Проверка без денег.")


def advance(state, candles, today):
    """Process every finished day the account has not seen. Returns the messages to send."""
    out = []
    first = state is None
    if first:
        state = {"started": candles[-1]["day"], "last_day": candles[-2]["day"], "account": strategy.new_account()}
    if candles[0]["day"] > state["last_day"]:
        raise ValueError("the bot was off for longer than the candle history")
    for i, c in enumerate(candles):
        if c["day"] <= state["last_day"]:
            continue
        r = strategy.rules(candles[:i + 1])
        events = strategy.step(state["account"], c, strategy.wants_long(r))
        state["last_day"] = c["day"]
        if first:
            out.append(status("👋 Бот запущен. Напишу при смене позиции и по понедельникам.", state["account"], c, r))
        for e in events:
            out.append(message(e, state["account"], c, r, today))
        if not first and not events and dt.date.fromisoformat(c["day"]).weekday() == 6:
            out.append(status("📅 Итоги недели, позиция без изменений", state["account"], c, r))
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
        r = strategy.rules(candles)
        return print(status("Пробный запуск", strategy.new_account(), candles[-1], r))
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

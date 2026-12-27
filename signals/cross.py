"""Vlad's EMA cross system: EMA15 x EMA50 on the daily chart, long and short, no filters. Pure functions.

A cross up closes the short and opens a long, a cross down does the opposite. There is no stop.
"""
import datetime as dt

from strategy import FEE, MIN_CANDLES, SLIPPAGE, START_CASH, ema

FAST, SLOW = 15, 50
BORROW = 0.0156  # a year, for the borrowed BTC of a short on Bybit EU margin


def signal(candles):
    """Side of the last close (+1 or -1), whether it has just changed, and the two averages."""
    if len(candles) < MIN_CANDLES:
        raise ValueError(f"need {MIN_CANDLES} candles, got {len(candles)}")
    close = [c["close"] for c in candles]
    fast, slow = ema(close, FAST), ema(close, SLOW)
    side = lambda i: 1 if fast[i] > slow[i] else -1
    return {"side": side(-1), "crossed": side(-1) != side(-2), "fast": fast[-1], "slow": slow[-1],
            "week": weekly_side(candles)}


def weekly_side(candles):
    """Side of EMA20 x EMA50 on finished weeks (Monday to Sunday, UTC). Information only, it does not change signals."""
    close = [c["close"] for c in candles if dt.date.fromisoformat(c["day"]).weekday() == 6]
    return 1 if ema(close, 20)[-1] > ema(close, 50)[-1] else -1


def new_account(cash=START_CASH):
    return {"cash": cash, "position": None, "trades": []}


def equity(account, price, day):
    """Account value before the fee for closing. A position is sized once, at entry, to the whole account."""
    p = account["position"]
    if not p:
        return account["cash"]
    days = (dt.date.fromisoformat(day) - dt.date.fromisoformat(p["day"])).days
    borrow = BORROW * days / 365.25 if p["side"] < 0 else 0
    return p["stake"] * (1 + p["side"] * (price / p["price"] - 1) - borrow)


def step(account, candle, s):
    """Apply one finished day. Returns the trade it closed (or None) and whether a position was opened.

    A new account waits for its first cross instead of joining a move that started earlier.
    """
    if not s["crossed"]:
        return None, False
    price, day, cost, closed = candle["close"], candle["day"], FEE + SLIPPAGE, None
    p = account["position"]
    if p:
        value = equity(account, price, day) - p["stake"] * price / p["price"] * cost
        closed = {"side": p["side"], "entry_day": p["day"], "entry": p["price"], "exit_day": day, "exit": price,
                  "net_pct": round((value / p["paid"] - 1) * 100, 2)}
        account["trades"].append(closed)
        account["cash"] = value
    paid = account["cash"]
    account["position"] = {"side": s["side"], "day": day, "price": price, "paid": paid, "stake": paid * (1 - cost)}
    account["cash"] = 0.0
    return closed, True

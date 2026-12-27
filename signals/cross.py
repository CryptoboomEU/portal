"""EMA15 x EMA50 on BTC, long and short, on two bar lengths at once: 24 h and 16 h. Pure functions.

A cross up closes the short and opens a long with the whole account; a cross down closes the long and opens
a short with half of it. There is no stop. Each bar length has its own account; money is not moved between them.
"""
import datetime as dt

from strategy import FEE, MIN_CANDLES, SLIPPAGE, ema

FAST, SLOW = 15, 50
SIZE = {1: 1.0, -1: 0.5}  # share of the account put into a long and into a short
BORROW = 0.0156  # a year, for the borrowed BTC of a short on Bybit EU margin
FRAMES = ("24h", "16h")
START_CASH = 1350.0  # each account, USDC


def signal(candles):
    """Side of the last close (+1 or -1), whether it has just changed, and the two averages."""
    if len(candles) < MIN_CANDLES:
        raise ValueError(f"need {MIN_CANDLES} candles, got {len(candles)}")
    close = [c["close"] for c in candles]
    fast, slow = ema(close, FAST), ema(close, SLOW)
    side = lambda i: 1 if fast[i] > slow[i] else -1
    return {"side": side(-1), "crossed": side(-1) != side(-2), "fast": fast[-1], "slow": slow[-1]}


def weekly_side(days):
    """Side of EMA20 x EMA50 on finished weeks (Monday to Sunday, UTC). Information only, it does not change signals."""
    close = [c["close"] for c in days if dt.date.fromisoformat(c["day"]).weekday() == 6]
    return 1 if ema(close, 20)[-1] > ema(close, 50)[-1] else -1


def bars_16h(eights):
    """Join 8 h candles in pairs. Bars are counted from 1970, so they close at 00:00, 16:00, 08:00 UTC and so on."""
    hour = lambda c: int(dt.datetime.fromisoformat(c["end"]).timestamp()) // 3600
    return [{**b, "open": a["open"], "high": max(a["high"], b["high"]), "low": min(a["low"], b["low"])}
            for a, b in zip(eights, eights[1:]) if hour(b) % 16 == 0]


def new_account(cash=START_CASH):
    return {"cash": cash, "position": None, "trades": []}


def equity(account, price, end):
    """Account value before the fee for closing. A position is sized once, at entry."""
    p = account["position"]
    if not p:
        return account["cash"]
    held = dt.datetime.fromisoformat(end) - dt.datetime.fromisoformat(p["end"])
    borrow = BORROW * held.total_seconds() / 86400 / 365.25 if p["side"] < 0 else 0
    return p["base"] + p["stake"] * (p["side"] * (price / p["price"] - 1) - borrow)


def step(account, candle, s):
    """Apply one finished bar. Returns the trade it closed (or None) and whether a position was opened.

    A new account waits for its first cross instead of joining a move that started earlier.
    """
    if not s["crossed"]:
        return None, False
    price, end, cost, closed = candle["close"], candle["end"], FEE + SLIPPAGE, None
    p = account["position"]
    if p:
        value = equity(account, price, end) - p["stake"] * price / p["price"] * cost
        closed = {"side": p["side"], "entry_end": p["end"], "entry": p["price"], "exit_end": end, "exit": price,
                  "net_pct": round((value / p["paid"] - 1) * 100, 2)}
        account["trades"].append(closed)
        account["cash"] = value
    paid, size = account["cash"], SIZE[s["side"]]
    account["position"] = {"side": s["side"], "end": end, "price": price, "paid": paid,
                           "base": paid * (1 - size * cost), "stake": paid * size * (1 - cost)}
    account["cash"] = 0.0
    return closed, True

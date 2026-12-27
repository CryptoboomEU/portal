"""Breakouts of channels and triangles on the daily BTC chart, long and short. Pure functions.

A swing high (low) is a candle whose high (low) is not beaten by SWING candles on each side, so it is known SWING days
later. The last two highs and two lows give two lines, straight on a log scale:
    rising channel: both go up; falling channel: both go down; triangle: highs fall, lows rise.
Highs rising with lows falling (a widening figure) is not traded. A figure is dropped once the lines meet, or when it is
extended further than its own length. A close above the upper line closes a short and opens a long with the whole account;
a close below the lower line closes a long and opens a short with half of it. The stop stands at the last swing on the
other side (the low for a long, the high for a short), at least MIN_STOP ATR from the entry.
"""
from math import exp, log

from cross import SIZE, equity
from strategy import FEE, MIN_CANDLES, SLIPPAGE

SWING = 8
ATR_LEN, MIN_STOP = 14, 0.5
START_CASH = 2700.0  # paper account, USDC


def swings(candles, n=SWING):
    """For every candle: the last four alternating swings known at its close, as (index, log price, +1 high / -1 low)."""
    high, low = [c["high"] for c in candles], [c["low"] for c in candles]
    last, out = [], []
    for i in range(len(candles)):
        p, found = i - n, []
        if p >= n:
            if high[p] >= max(high[p - n:i + 1]):
                found.append((p, log(high[p]), 1))
            if low[p] <= min(low[p - n:i + 1]):
                found.append((p, log(low[p]), -1))
        for s in found:
            if last and last[-1][2] == s[2]:
                if (s[1] - last[-1][1]) * s[2] > 0:  # the same side again: keep the more extreme one
                    last = last[:-1] + [s]
            elif not last or s[0] > last[-1][0]:
                last = last[-3:] + [s]
        out.append(last)
    return out


def figure(points, i):
    """The two lines at candle i in logs and the kind of figure, or None when there is no valid one."""
    if len(points) < 4 or i - points[3][0] > points[3][0] - points[0][0]:
        return None
    line = {}
    for a, b in ((points[0], points[2]), (points[1], points[3])):
        slope = (b[1] - a[1]) / (b[0] - a[0])
        line[a[2]] = (b[1] + slope * (i - b[0]), slope)
    (upper, up), (lower, low) = line[1], line[-1]
    if upper <= lower:
        return None
    kind = ("rising" if low > 0 else "widening") if up > 0 else ("triangle" if low > 0 else "falling")
    return {"kind": kind, "upper": upper, "lower": lower}


def signal(candles):
    """What the last close did: side +1 (up breakout), -1 (down) or 0, the line it broke, the stop, and the current figure."""
    if len(candles) < MIN_CANDLES:
        raise ValueError(f"need {MIN_CANDLES} candles, got {len(candles)}")
    side, kind, level, known, done = 0, None, None, None, set()
    points = swings(candles)
    for i, c in enumerate(candles):
        if points[i] != known:
            known, done = points[i], set()
        side, f = 0, figure(points[i], i)
        if f:
            close = log(c["close"])
            side = 1 if close > f["upper"] else -1 if close < f["lower"] else 0
            if side in done:  # each line of a figure can be broken once
                side = 0
            elif side:
                done.add(side)
                kind, level = f["kind"], exp(f["upper"] if side > 0 else f["lower"])
                if kind == "widening":
                    side = 0
    out = {"side": side, "kind": kind if side else None, "level": level if side else None, "stop": None, "figure": None}
    if f:
        out["figure"] = {"kind": f["kind"], "upper": exp(f["upper"]), "lower": exp(f["lower"])}
    if side:
        swing = next(s[1] for s in reversed(known) if s[2] == -side)
        out["stop"] = exp(close - side * max((close - swing) * side, MIN_STOP * atr(candles) / c["close"]))
    return out


def atr(candles, n=ATR_LEN):
    out = candles[0]["high"] - candles[0]["low"]
    for a, b in zip(candles, candles[1:]):
        out += (max(b["high"], a["close"]) - min(b["low"], a["close"]) - out) / n
    return out


def step(account, candle, s):
    """Apply one finished day. Returns the trade it closed (or None) and whether a position was opened.

    The stop fills inside the day, signals at the close. A new account waits for its first breakout.
    """
    p, cost, closed, leave = account["position"], FEE + SLIPPAGE, None, None
    if p and (candle["low"] <= p["stop"] if p["side"] > 0 else candle["high"] >= p["stop"]):
        leave = (min if p["side"] > 0 else max)(candle["open"], p["stop"]), "stop"
    elif p and s["side"] == -p["side"]:
        leave = candle["close"], "signal"
    if leave:
        price, reason = leave
        value = equity(account, price, candle["end"]) - p["stake"] * price / p["price"] * cost
        closed = {"side": p["side"], "entry_day": p["day"], "entry": p["price"], "exit_day": candle["day"], "exit": price,
                  "net_pct": round((value / p["paid"] - 1) * 100, 2), "reason": reason}
        account["trades"].append(closed)
        account.update(cash=value, position=None)
    if not s["side"] or account["position"]:
        return closed, False
    paid, size = account["cash"], SIZE[s["side"]]
    account["position"] = {"side": s["side"], "day": candle["day"], "end": candle["end"], "price": candle["close"], "stop": s["stop"],
                           "paid": paid, "base": paid * (1 - size * cost), "stake": paid * size * (1 - cost)}
    account["cash"] = 0.0
    return closed, True

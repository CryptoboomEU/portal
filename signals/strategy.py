"""The strategy: daily BTC trend following, long or in USDC. Pure functions, no network, no dependencies.

A candle is a dict with day (YYYY-MM-DD, UTC), open, high, low, close. Lists are oldest first.
"""

SMA_LEN, EMA_FAST, EMA_SLOW = 100, 20, 100
BREAK_IN, BREAK_OUT = 50, 25
STOP = 0.15
FEE, SLIPPAGE = 0.0025, 0.0002  # per side: Bybit EU spot market order, plus an assumed slippage
START_CASH = 2700.0  # paper account, USDC
MIN_CANDLES = 400  # enough for the averages to forget how they were seeded


def ema(values, n):
    out, k = [values[0]], 2 / (n + 1)
    for v in values[1:]:
        out.append(out[-1] + k * (v - out[-1]))
    return out


def rules(candles):
    """The three conditions at the close of the last candle, with the levels behind them."""
    if len(candles) < MIN_CANDLES:
        raise ValueError(f"need {MIN_CANDLES} candles, got {len(candles)}")
    close = [c["close"] for c in candles]
    sma = sum(close[-SMA_LEN:]) / SMA_LEN
    fast, slow = ema(close, EMA_FAST)[-1], ema(close, EMA_SLOW)[-1]
    breakout = False
    for i in range(BREAK_IN, len(candles)):
        if close[i] < min(c["low"] for c in candles[i - BREAK_OUT:i]):
            breakout = False
        elif close[i] > max(c["high"] for c in candles[i - BREAK_IN:i]):
            breakout = True
    return {"above_sma": close[-1] > sma, "ema_cross": fast > slow, "breakout": breakout,
            "sma": sma, "ema_fast": fast, "ema_slow": slow}


def wants_long(r):
    return r["above_sma"] + r["ema_cross"] + r["breakout"] >= 2


def new_account(cash=START_CASH):
    return {"cash": cash, "position": None, "wait": False, "trades": []}


def equity(account, price):
    p = account["position"]
    return account["cash"] + (p["units"] * price if p else 0)


def step(account, candle, long_now):
    """Apply one finished day to the paper account and return its events: "stop", "sell" or "buy".

    The stop fills inside the day. Signals fill at the close, because the next day opens at once.
    After a stop the account waits until the strategy itself has left the market.
    """
    events, cost = [], FEE + SLIPPAGE

    def leave(price, reason):
        p = account["position"]
        account["cash"] += p["units"] * price * (1 - cost)
        account["trades"].append({"entry_day": p["day"], "entry": p["price"], "exit_day": candle["day"], "exit": price,
                                  "net_pct": round((price / p["price"] * (1 - cost) ** 2 - 1) * 100, 2), "reason": reason})
        account["position"] = None
        events.append(reason)

    p = account["position"]
    if p and candle["low"] <= p["stop"]:
        leave(min(candle["open"], p["stop"]), "stop")
        account["wait"] = True
    if not long_now:
        account["wait"] = False
        if account["position"]:
            leave(candle["close"], "sell")
    elif not account["position"] and not account["wait"]:
        price = candle["close"]
        account["position"] = {"day": candle["day"], "price": price, "stop": price * (1 - STOP),
                               "units": account["cash"] * (1 - cost) / price}
        account["cash"] = 0.0
        events.append("buy")
    return events

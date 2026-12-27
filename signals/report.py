"""Monthly report on the paper accounts: result, trades, and a check that the live run followed the rules. No network.

At the start of a month the bot keeps a snapshot of every account. At the end the same candles are run through the
rules again from that snapshot, and the trades, positions and balances must come out the same.
"""
import copy
import datetime as dt
import math

import cross
import figures
import strategy

START = strategy.START_CASH + cross.START_CASH * len(cross.FRAMES) + figures.START_CASH
PLAN_END, PLAN_SIGNALS = "2027-03-31", 8  # paper trading before real money, agreed on 2026-12-27
STOP_LINE = -35  # %, the deepest drawdown of the four accounts together in tests since 2018
MONTHS = "Январь Февраль Март Апрель Май Июнь Июль Август Сентябрь Октябрь Ноябрь Декабрь".split()
SIDE = {1: "лонг", -1: "шорт"}


def accounts(state):
    """All accounts by number."""
    return {1: state["account"], **{n: state["cross"][f] for n, f in enumerate(cross.FRAMES, 2)}, 4: state["figures"]}


def values(state, c):
    """Account values at the close of day c, before the fee for closing."""
    return {n: strategy.equity(a, c["close"]) if n == 1 else cross.equity(a, c["close"], c["end"]) for n, a in accounts(state).items()}


def snapshot(state, c):
    return {"after": c["day"], "last_16h": state["last_16h"], "btc": c["close"], "values": {str(n): v for n, v in values(state, c).items()},
            "accounts": {str(n): {**copy.deepcopy(a), "trades": []} for n, a in accounts(state).items()},
            "signals": len(state["signals"]),
            "trades": {str(n): len(a["trades"]) for n, a in accounts(state).items()}}


def track(state, c):
    """Remember the highest total and the deepest fall from it, once a day."""
    total = sum(values(state, c).values())
    state["peak"] = max(state.get("peak", START), total)
    state["worst"] = min(state.get("worst", 0.0), (total / state["peak"] - 1) * 100)


def is_month_end(day):
    return (dt.date.fromisoformat(day) + dt.timedelta(1)).day == 1


def month_trades(state, n):
    return accounts(state)[n]["trades"][state["month"]["trades"][str(n)]:]


def same(a, b):
    """Equal, with a little room in numbers: the averages start from a slightly different first candle."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-3, abs_tol=0.02)
    return a == b


def mismatches(state, days, bars):
    """Numbers of the accounts that differ from a clean run of the rules since the snapshot."""
    m = state["month"]
    again = copy.deepcopy(m["accounts"])
    for i, c in enumerate(days):
        if m["after"] < c["day"] <= days[-1]["day"]:
            seen = days[:i + 1]
            strategy.step(again["1"], c, strategy.wants_long(strategy.rules(seen)))
            cross.step(again[str(2 + cross.FRAMES.index("24h"))], c, cross.signal(seen))
            figures.step(again["4"], c, figures.signal(seen))
    for i, b in enumerate(bars):
        if m["last_16h"] < b["end"] <= state["last_16h"]:
            cross.step(again[str(2 + cross.FRAMES.index("16h"))], b, cross.signal(bars[:i + 1]))
    return [n for n, a in accounts(state).items() if not same({**a, "trades": month_trades(state, n)}, again[str(n)])]


def pct(x):
    x = round(x, 1) or 0.0  # no "−0,0"
    return f"{x:+.1f}%".replace(".", ",").replace("-", "−") if x else "0,0%"


def usd(x):
    return f"{x:,.0f}".replace(",", " ")


def date(end, day, inside=False):
    """Date of a fill: signals fill when a candle closes, which for a day is the next date; a stop fills inside the day."""
    d = dt.date.fromisoformat(end[:10]) if end else dt.date.fromisoformat(day) + dt.timedelta(not inside)
    return f"{d:%d.%m}"


def account_lines(state, n, name, c, value):
    p, before = accounts(state)[n]["position"], state["month"]["values"][str(n)]
    where = "без позиции"
    if p:
        where = f"{SIDE[p.get('side', 1)]} с {date(p.get('end'), p.get('day'))} по {usd(p['price'])}"
    lines = [f"{name}: {usd(value)} USDC ({pct((value / before - 1) * 100)}), {where}"]
    for t in month_trades(state, n):
        stop = t.get("reason") == "stop"
        start, end = date(t.get("entry_end"), t.get("entry_day")), date(t.get("exit_end"), t.get("exit_day"), stop)
        lines.append(f"  • {SIDE[t.get('side', 1)]} {start}–{end}, {usd(t['entry'])} → {usd(t['exit'])}: {pct(t['net_pct'])}"
                     + (" (стоп)" if stop else ""))
    return "\n".join(lines)


def signal_lines(state):
    new = state["signals"][state["month"]["signals"]:]
    if not new:
        return "Сигналов за месяц не было, это нормально."
    late = [(dt.datetime.fromisoformat(s["sent"]) - dt.datetime.fromisoformat(s["end"])).total_seconds() / 60 for s in new]
    out = f"Сигналов: {len(new)}. Сообщение после закрытия свечи: в среднем через {sum(late) / len(late):.0f} мин, самое позднее через {max(late):.0f} мин."
    moved = [abs(s["live"] / s["price"] - 1) * 100 for s in new if s.get("live")]
    if moved:
        mean, top = (f"{x:.2f}".replace(".", ",") for x in (sum(moved) / len(moved), max(moved)))
        out += f"\nЦена к моменту сообщения отличалась от цены в учёте в среднем на {mean}%, максимум на {top}% (Binance)."
    return out


def plan_line(state, day):
    n = len(state["signals"])
    if day < PLAN_END:
        return f"План: наблюдаем без денег до {dt.date.fromisoformat(PLAN_END):%d.%m.%Y} и не меньше {PLAN_SIGNALS} сигналов. Сейчас сигналов: {n}."
    if n < PLAN_SIGNALS:
        return f"План: срок наблюдения вышел, но сигналов пока {n} из {PLAN_SIGNALS}. Ждём."
    return f"План: срок наблюдения вышел, сигналов {n}. Можно решать, переходить ли к малой сумме."


def text(state, days, bars, names):
    c, m = days[-1], state["month"]
    now, before = values(state, c), sum(m["values"].values())
    total, day = sum(now.values()), dt.date.fromisoformat(c["day"])
    first = dt.date.fromisoformat(m["after"]) + dt.timedelta(1)
    wrong = mismatches(state, days, bars)
    check = ("✅ Сверка: сделки, позиции и суммы совпали с повторным расчётом по правилам." if not wrong else
             "⚠️ Сверка: счета " + ", ".join(map(str, wrong)) + " расходятся с повторным расчётом по правилам. Нужно разобраться, покажи это сообщение Claude.")
    fall = (total / state["peak"] - 1) * 100
    alarm = f"\n⚠️ Просадка глубже {STOP_LINE}%, хуже всей истории с 2018 года. Пора остановиться и разобраться.".replace("-", "−") if state["worst"] < STOP_LINE else ""
    return (f"🗓 Отчёт за месяц: {MONTHS[day.month - 1]} {day.year}" + (f" (с {first:%d.%m})" if first.day > 1 else "") + "\n\n"
            f"Портфель, четыре счёта: {usd(total)} USDC\nЗа месяц: {pct((total / before - 1) * 100)}, BTC: {pct((c['close'] / m['btc'] - 1) * 100)}\n"
            f"С начала: {pct((total / START - 1) * 100)}\nПросадка от максимума: сейчас {pct(fall)}, худшая {pct(state['worst'])}{alarm}\n\n"
            + "\n".join(account_lines(state, n, names[n], c, v) for n, v in now.items())
            + f"\n\n{signal_lines(state)}\n{check}\n\n{plan_line(state, c['day'])}\nУчебные счета, без денег. Статистика, а не рекомендация.")

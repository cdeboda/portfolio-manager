"""Pure rebalancing logic. Suggests trades only; nothing here talks to a broker.

Conventions
-----------
* Targets are percentages by group and should sum to 100.
* Only invested holdings count. Uninvested account cash is left out of balances and targets;
  the user chooses how much cash to add to a rebalance (`cash_in`).
* Drift is measured in percentage points: current % minus target %.
* Positive dollar amounts are buys, negative are sells.
"""
from __future__ import annotations

import math

import pandas as pd

from .classify import share_class

UNASSIGNED = "Unassigned"
TAX_LABEL = {"taxable": "Taxable", "traditional": "Traditional", "roth": "Roth"}
GAIN_NOTE = "Taxable gain: check if it's short or long term."
IRAS = ("traditional", "roth")  # no tax on their trades, and a wash sale that ends in one loses the loss for good


def adds_up(targets: float) -> bool:
    """Whether a total of targets counts as 100%: anything that shows as 100.0%, as three times 33.33 can't be exactly 100."""
    return abs(targets - 100) < 0.05


def _to_100(targets: dict[str, float]) -> dict[str, float]:
    total = sum(targets.values())
    return targets if total == 100 else {g: t * 100 / total for g, t in targets.items()}


def current_by_group(holdings: pd.DataFrame) -> pd.Series:
    """Invested dollar value by group. `holdings` needs columns group and value."""
    s = holdings.groupby("group")["value"].sum() if len(holdings) else pd.Series(dtype=float)
    return s.astype(float)


def allocation_table(current: pd.Series, targets: dict[str, float], threshold: float,
                     after: pd.Series | None = None) -> pd.DataFrame:
    """Current vs target for each group, with drift and an out-of-band flag.

    With `after` (values once the suggested trades are done), adds After % and After drift columns."""
    idx = [*targets.keys(), *current.index] + (list(after.index) if after is not None else [])
    groups = list(dict.fromkeys(idx))
    total = float(current.sum())
    after_total = float(after.sum()) if after is not None else 0.0
    rows = []
    for g in groups:
        cur = float(current.get(g, 0.0))
        tgt = float(targets.get(g, 0.0))
        cur_pct = cur / total * 100 if total else 0.0
        drift = cur_pct - tgt
        rows.append(
            {
                "Group": g,
                "Value": cur,
                "Current %": cur_pct,
                "Target %": tgt,
                "Drift (pts)": drift,
                "Target value": tgt / 100 * total,
                "Out of band": abs(drift) > threshold and total > 0,
            }
        )
        if after is not None:
            a_pct = float(after.get(g, 0.0)) / after_total * 100 if after_total else 0.0
            rows[-1]["After trades %"] = a_pct
            rows[-1]["After drift (pts)"] = a_pct - tgt
    return pd.DataFrame(rows)


def values_after(current: pd.Series, trades: pd.DataFrame) -> pd.Series:
    """Holdings value by label once the suggested trades are done. `trades` uses the same labels in Group."""
    if trades is None or trades.empty:
        return current.astype(float)
    delta = trades.groupby("Group")["Amount ($)"].sum()
    return current.astype(float).add(delta, fill_value=0.0).clip(lower=0.0)


def by_ticker(holdings: pd.DataFrame) -> pd.DataFrame:
    """Treat every ticker as its own group, for accounts that target individual tickers."""
    h = holdings.copy()
    h["group"] = h["symbol"]
    return h


def rollup_ticker_targets(ticker_targets: dict[str, float], symbol_group: dict[str, str]) -> dict[str, float]:
    """Turn ticker targets into group targets, using each ticker's group (Unassigned if none)."""
    out: dict[str, float] = {}
    for sym, pct in ticker_targets.items():
        g = symbol_group.get(sym) or UNASSIGNED
        out[g] = out.get(g, 0.0) + pct
    return out


def blended_targets(parts: list[tuple[float, dict[str, float]]]) -> dict[str, float]:
    """Value-weighted mix of several accounts' targets: the implied overall target."""
    total = sum(v for v, _ in parts)
    out: dict[str, float] = {}
    if total <= 0:
        return out
    for value, tg in parts:
        for g, p in tg.items():
            out[g] = out.get(g, 0.0) + p * value / total
    return out


def plan_group_trades(
    current: pd.Series,
    targets: dict[str, float],
    *,
    cash_in: float = 0.0,
    mode: str = "full",
    threshold: float = 5.0,
    unit: str = "group",
) -> tuple[dict[str, float], str]:
    """Dollar change per group. Buys and sells net out to `cash_in` (the cash added to this rebalance).

    mode="full": if any group is out of band, move every group to target using the invested balance
                 plus cash_in. If nothing is out of band, only cash_in is invested, without selling.
    mode="deposits": never sell. cash_in first brings groups that would end more than `threshold` points below
                 target up to that line (so cash_needed's in_band amount is enough), then goes to underweight
                 groups in proportion to how far below target each one still is.
    `unit` is what the explanation calls a line: "group" or "ticker".
    Returns (changes, explanation).
    """
    cash_in = max(float(cash_in or 0.0), 0.0)
    current = current.astype(float)
    invested = float(current.sum())
    total = invested + cash_in
    if total <= 0:
        return {}, "Nothing to rebalance yet: no invested holdings and no cash added."
    tsum = sum(targets.values())
    if not adds_up(tsum):
        return {}, f"Targets add up to {tsum:.1f}%, not 100%. Fix them on the Targets page."
    targets = _to_100(targets)

    drifted = [
        g for g in set(targets) | set(current.index)
        if invested > 0 and abs(float(current.get(g, 0.0)) / invested * 100 - targets.get(g, 0.0)) > threshold
    ]

    if mode == "full" and drifted:
        changes = {
            g: targets.get(g, 0.0) / 100 * total - float(current.get(g, 0.0))
            for g in set(targets) | set(current.index)
            if g != UNASSIGNED
        }
        extra = f" Includes ${cash_in:,.2f} of added cash." if cash_in else ""
        return changes, "Out of band: " + ", ".join(sorted(drifted)) + ". Full rebalance back to target." + extra

    if cash_in <= 0.005:
        if mode == "full":
            return {}, f"Every {unit} is within the drift threshold. Add cash in the sidebar to get buy suggestions."
        return {}, "No cash added. Enter an amount under Cash to add in the sidebar to get buy suggestions."

    changes: dict[str, float] = {}
    left = cash_in
    for short in (threshold, 0.0):  # first to the edge of the band, then toward the targets
        shortfall = {g: max(0.0, (targets[g] - short) / 100 * total - float(current.get(g, 0.0)) - changes.get(g, 0.0)) for g in targets}
        need = sum(shortfall.values())
        part = min(left / need, 1.0) if need > 0 else 0.0
        for g, sh in shortfall.items():
            if sh * part > 0:
                changes[g] = changes.get(g, 0.0) + sh * part
        left = max(left - need, 0.0)
    if left > 0:
        for g, pct in targets.items():
            changes[g] = changes.get(g, 0.0) + left * pct / 100
    why = f"Buy only, no sells: adding cash to underweight {unit}s, the ones furthest below target first."
    if mode == "full":
        why = f"Every {unit} is within the drift threshold, so only the added cash is invested (no sells)."
    return changes, why


def fit_min_trade(changes: dict[str, float], current: pd.Series, min_trade: float) -> dict[str, float]:
    """Adjust planned changes so none is under `min_trade` and the buys are still paid for.

    Dropping small trades one by one can leave buys with no sells to fund them, or drop every buy when a little
    cash is split many ways. Instead the money goes to the lines that need it most: the smallest trades are
    folded into the bigger ones on the same side, and buys always equal the sells plus the cash added.
    """
    changes = {g: float(v) for g, v in changes.items() if abs(v) >= 0.005}
    if min_trade <= 0 or all(abs(v) >= min_trade - 0.005 for v in changes.values()):
        return changes
    cash_in = max(sum(changes.values()), 0.0)
    # A holding worth less than the minimum can't be sold in a big enough trade, so it stays.
    sells = {g: -v for g, v in changes.items() if v < 0 and float(current.get(g, 0.0)) >= min_trade - 0.005}
    sells = _fold_small(sells, sum(sells.values()), min_trade, {g: float(current.get(g, 0.0)) for g in sells})
    buys = _fold_small({g: v for g, v in changes.items() if v > 0}, sum(sells.values()) + cash_in, min_trade)
    return {**{g: -v for g, v in sells.items()}, **buys}


def _fold_small(amounts: dict[str, float], total: float, smallest: float, most: dict[str, float] | None = None) -> dict[str, float]:
    """Split `total` over the biggest of `amounts` so each gets at least `smallest`, and no more than `most` allows."""
    planned = sum(amounts.values())
    if planned <= 0 or total < smallest - 0.005:
        return {}
    ranked = sorted(((g, v * total / planned) for g, v in amounts.items()), key=lambda x: (-x[1], str(x[0])))
    out: dict[str, float] = {}
    for g, v in ranked:
        v = max(v, smallest)
        if out and sum(out.values()) + v > total + 0.005:
            break
        out[g] = min(v, total)
    left = total - sum(out.values())
    while left > 0.005:
        room = {g: v for g, v in out.items() if most is None or v < most[g] - 0.005}
        if not room:
            break
        base = sum(room.values())
        for g, v in room.items():
            add = left * v / base
            out[g] = v + (add if most is None else min(add, most[g] - v))
        left = total - sum(out.values())
    return out


def wash_sales(plans: list[tuple[str, str, pd.DataFrame]], exempt=lambda symbol: False) -> list[dict]:
    """Suggested sales at a loss in a taxable account whose ticker another account is told to buy.

    `plans` is (account, tax type, its symbol_trades). `exempt` says which tickers the rule doesn't cover (coins).
    Returns symbol, loss (positive dollars), seller, buyer and roth (the buyer is a Roth or a Traditional IRA) for each pair.
    """
    out = []
    for seller, tax, sold in plans:
        if tax != "taxable" or sold is None or sold.empty:
            continue
        for s in sold[sold["Action"] == "SELL"].to_dict("records"):
            sym, gain = s["Symbol"], s["Est. gain ($)"]
            if gain is None or pd.isna(gain) or gain >= 0 or exempt(sym):
                continue
            for buyer, buyer_tax, bought in plans:
                if buyer == seller or bought is None or bought.empty:
                    continue
                if ((bought["Action"] == "BUY") & (bought["Symbol"].map(share_class) == share_class(sym))).any():
                    out.append(dict(symbol=sym, loss=-float(gain), seller=seller, buyer=buyer, roth=buyer_tax in IRAS))
    return out


def wash_sales_placed(plans: list[tuple[str, str, pd.DataFrame]], placed: list[dict], exempt=lambda symbol: False) -> list[dict]:
    """Suggested trades that could make a wash sale with one already placed in the last 30 days.

    `plans` is as in wash_sales. `placed` are those trades: account, tax, type (buy or sell), symbol, day, gain.
    Either the plan buys what a taxable account sold at a loss, or it sells at a loss what any account bought.
    One row per plan account, ticker and other account: symbol, action (BUY or SELL, in the plan), account, other, day
    (the latest), loss (None when a sell doesn't say its gain, so it isn't known), and roth (the buyer is a Roth or a Traditional IRA)."""
    out: dict[tuple, dict] = {}
    for account, tax, trades in plans:
        for t in [] if trades is None or trades.empty else trades.to_dict("records"):
            sym, est = t["Symbol"], t["Est. gain ($)"]
            at_loss = tax == "taxable" and est is not None and not pd.isna(est) and est < 0
            if exempt(sym) or (t["Action"] == "SELL" and not at_loss):
                continue
            for p in placed:
                if share_class(p["symbol"]) != share_class(sym) or p["type"] != ("sell" if t["Action"] == "BUY" else "buy"):
                    continue
                gain = p["gain"]
                if t["Action"] == "BUY" and (p["tax"] != "taxable" or (gain is not None and gain >= 0)):
                    continue
                roth = (tax if t["Action"] == "BUY" else p["tax"]) in IRAS
                x = out.setdefault((account, sym, t["Action"], p["account"]), dict(
                    symbol=sym, action=t["Action"], account=account, other=p["account"], day=p["day"], roth=roth,
                    loss=-float(est) if t["Action"] == "SELL" else None))
                x["day"] = max(x["day"], p["day"])
                if t["Action"] == "BUY" and gain is not None:
                    x["loss"] = (x["loss"] or 0.0) - float(gain)
    return list(out.values())


def cash_needed(current: pd.Series, targets: dict[str, float], threshold: float = 0.0) -> dict:
    """Cash to add so a buy-only rebalance reaches the targets without selling anything.

    exact:   every targeted line lands exactly on target.
    in_band: every line ends within the drift threshold (usually much less cash): overweight lines are diluted
             and underweight lines are bought up to at least target minus threshold. None if no amount works.
    blocked: held lines with a 0% target; only selling can bring those to 0, so `exact` ignores them
             (they're still counted toward `in_band`, which only needs them under the threshold).
    """
    invested = float(current.astype(float).sum())
    out = {"exact": 0.0, "in_band": 0.0, "blocked": []}
    if invested <= 0 or not adds_up(sum(targets.values())):
        return out
    targets = _to_100(targets)
    need_exact, need_band = invested, invested
    for g, v in current.items():
        v = float(v)
        if v <= 0:
            continue
        t = float(targets.get(g, 0.0))
        if t > 0:
            need_exact = max(need_exact, v / (t / 100))
            need_band = max(need_band, v / ((t + threshold) / 100))
        else:
            out["blocked"].append(g)
            if threshold > 0:
                need_band = max(need_band, v / (threshold / 100))
    # Underweight lines must also be bought up to (target - threshold). With total T after adding cash, the
    # buys needed are sum(max(value, (target - threshold)% * T)) and that has to fit inside T. The left side
    # grows more slowly than T, so search for the smallest T that fits.
    vals = {g: max(float(v), 0.0) for g, v in current.items()}

    def fits(total: float) -> bool:
        floor = sum(max(v, max(float(targets.get(g, 0.0)) - threshold, 0.0) / 100 * total) for g, v in vals.items())
        floor += sum(max(float(t) - threshold, 0.0) / 100 * total for g, t in targets.items() if g not in vals)
        return floor <= total * (1 + 1e-9)

    if out["blocked"] and threshold <= 0:
        out["exact"] = max(need_exact - invested, 0.0)
        out["in_band"] = None  # a 0%-target holding can't get within 0 pts without selling it
        return out
    lo, hi = need_band, need_band
    while not fits(hi) and hi < invested * 1e6:
        hi *= 2
    if not fits(hi):
        out["exact"] = max(need_exact - invested, 0.0)
        out["in_band"] = None
        return out
    if not fits(lo):
        for _ in range(100):
            mid = (lo + hi) / 2
            lo, hi = (lo, mid) if fits(mid) else (mid, hi)
        need_band = hi
    out["exact"] = max(need_exact - invested, 0.0)
    out["in_band"] = max(min(need_band, need_exact if not out["blocked"] else need_band) - invested, 0.0)
    return out


def symbol_trades(
    group_changes: dict[str, float],
    holdings: pd.DataFrame,
    *,
    account: str,
    tax_type: str,
    preferred: dict[str, str | None],
    min_trade: float = 0.0,
    prices: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Turn group-level dollar changes into ticker-level suggestions for one account.

    Buys go to the group's preferred ticker, else the account's largest holding in that group.
    Sells in a taxable account take the smallest gain per dollar first (losses before gains)
    to keep realized gains low; sells in a Roth or Traditional IRA take the largest position first.
    """
    prices = dict(prices or {})
    for r in holdings.itertuples():
        prices.setdefault(r.symbol, r.price)
    label = TAX_LABEL.get(tax_type, tax_type)
    rows = []
    for group, amt in sorted(group_changes.items(), key=lambda kv: kv[1]):  # sells first
        if abs(amt) < max(min_trade - 0.005, 0.01):
            continue
        in_group = holdings[holdings["group"] == group]
        if amt > 0:
            sym = buy_pick(group, holdings, preferred)
            price = prices.get(sym) if sym else None
            rows.append(
                _row(account, label, "BUY", sym or f"(pick a fund for {group})", group, amt, price, None,
                     _buy_note(tax_type, sym, price))
            )
            continue
        remaining = -amt
        lots = in_group.copy()
        if tax_type == "taxable":
            lots["gain_ratio"] = lots.apply(
                lambda r: (r.price - r.avg_cost) / r.price if pd.notna(r.avg_cost) and r.price else 0.0, axis=1
            )
            lots = lots.sort_values(["gain_ratio", "value"], ascending=[True, False])
        else:
            lots = lots.sort_values("value", ascending=False)
        for r, take in zip(lots.itertuples(), _split_sale(list(lots["value"].astype(float)), remaining, min_trade)):
            if take < 0.005:
                continue
            whole = abs(take - r.value) < 0.005  # selling all of it: its exact shares, so nothing is left and it isn't too many
            shares = (float(r.shares) if whole and "shares" in lots else take / r.price) if r.price else None
            gain = (r.price - r.avg_cost) * shares if tax_type == "taxable" and pd.notna(r.avg_cost) and shares else None
            if tax_type in IRAS:
                note = "Inside Roth: no tax on this sale." if tax_type == "roth" else "Inside a Traditional IRA: no tax on this sale."
            elif gain is None:
                note = "Taxable sale: add average cost to see the gain."
            elif gain >= 0:
                note = GAIN_NOTE
            else:
                note = "Taxable loss: wash-sale rules apply if you rebuy within 30 days."
            rows.append(_row(account, label, "SELL", r.symbol, group, -take, r.price, gain, note, shares if whole else None))
    cols = ["Account", "Tax", "Action", "Symbol", "Group", "Amount ($)", "Est. shares", "Price", "Est. gain ($)", "Note"]
    return pd.DataFrame(rows, columns=cols)


def term_note(buys: dict | None) -> str:
    """The note for a taxable sale at a gain, from activity.last_year_buys() of its ticker in the account. Only a hint: the
    broker decides which shares are sold, and buys that aren't recorded aren't known."""
    if not buys:
        return GAIN_NOTE
    if buys["latest"]:
        d = pd.Timestamp(buys["latest"])
        when = f"the past year (last on {d:%b} {d.day}, {d.year})."
        return ("Taxable gain: part may be short term, as you bought some in " if buys["older"] else
                "Taxable gain: may be short term, as all your recorded buys are from ") + when
    return "Taxable gain: likely long term, with no buys recorded in the past year" + (" (reinvested dividends may be short term)." if buys["paid"] else ".")


def buy_pick(group: str, holdings: pd.DataFrame, preferred: dict[str, str | None]) -> str | None:
    """The ticker a buy in this group goes to: the preferred one, else the largest holding in it, else None."""
    pick = preferred.get(group)
    if isinstance(pick, str) and pick:  # none set: None, or NaN from the database
        return pick
    in_group = holdings[holdings["group"] == group]
    return in_group.sort_values("value", ascending=False)["symbol"].iloc[0] if len(in_group) else None


def whole_buys(buys: dict[str, float], prices: dict[str, float | None], budget: float, min_trade: float = 0.0) -> dict[str, float]:
    """Buys as amounts of whole shares that together cost no more than `budget`. Those without a price in `prices` (coins, or
    a ticker whose price isn't known) keep their amount.

    Each is rounded down, then what's left buys one more share where the amount is furthest below the plan, if it's enough. One
    that ends under `min_trade` is left out."""
    planned = sum(buys.values())
    scale = min(budget / planned, 1.0) if planned > 0 else 0.0
    want = {g: v * scale for g, v in buys.items()}
    out = {g: math.floor(v / prices[g] + 1e-9) * prices[g] if prices.get(g) else v for g, v in want.items()}
    left = budget - sum(out.values())
    for g in sorted(want, key=lambda g: out[g] - want[g]):
        if prices.get(g) and want[g] - out[g] > 0.005 and prices[g] <= left + 0.005:
            out[g] += prices[g]
            left -= prices[g]
    return {g: v for g, v in out.items() if v > 0.005 and v >= min_trade - 0.005}


def whole_share_trades(trades: pd.DataFrame, holdings: pd.DataFrame, cash_in: float = 0.0, min_trade: float = 0.0,
                       exempt=lambda symbol: False) -> pd.DataFrame:
    """symbol_trades in whole shares, for a broker without fractional ones. `exempt` says which tickers can be split (coins).

    Sells are rounded down, except one of a whole holding, and the buys never cost more than the sells and `cash_in` bring."""
    if trades.empty:
        return trades
    held = dict(zip(holdings["symbol"], holdings["shares"].astype(float)))
    rows = trades.to_dict("records")
    for r in rows:
        if r["Action"] != "SELL" or not r["Price"] or exempt(r["Symbol"]) or abs(r["Est. shares"] - held.get(r["Symbol"], 0.0)) < 1e-6:
            continue
        n = math.floor(r["Est. shares"] + 1e-6)
        if n * r["Price"] < min_trade - 0.005:
            n = 0  # too small now
        if pd.notna(r["Est. gain ($)"]):
            r["Est. gain ($)"] = round(r["Est. gain ($)"] * n / r["Est. shares"], 2)
        r["Est. shares"], r["Amount ($)"] = float(n), -round(n * r["Price"], 2)
    buys = {i: r for i, r in enumerate(rows) if r["Action"] == "BUY"}
    # A price that isn't known is None, or NaN in a table that has others
    prices = {i: None if exempt(r["Symbol"]) or not r["Price"] or pd.isna(r["Price"]) else float(r["Price"]) for i, r in buys.items()}
    budget = max(cash_in, 0.0) - sum(r["Amount ($)"] for r in rows if r["Action"] == "SELL")
    whole = whole_buys({i: r["Amount ($)"] for i, r in buys.items()}, prices, budget, min_trade)
    for i, r in buys.items():
        r["Amount ($)"] = round(whole.get(i, 0.0), 2)
        if r["Price"] and pd.notna(r["Price"]):
            r["Est. shares"] = round(whole.get(i, 0.0) / r["Price"], 0 if prices[i] else share_decimals(r["Price"]))
    return pd.DataFrame([r for r in rows if abs(r["Amount ($)"]) >= 0.005], columns=trades.columns)


def cash_that_works(current: pd.Series, targets: dict[str, float], threshold: float, start: float, min_trade: float = 0.0,
                    prices: dict[str, float | None] | None = None) -> float:
    """The cash_needed in_band amount, raised until the buys suggested for it really get every line within the threshold.

    Splitting a small amount can leave buys under `min_trade`, which are folded into others, and with `prices` (by line) the
    buys are in whole shares. More cash isn't always better, so amounts are tried upward, in cents, and the first that works
    is narrowed down."""
    if threshold <= 0:  # nothing short of the exact amount
        return start
    now = {g: float(v) for g, v in current.items()}

    def works(cash: float) -> bool:
        buys = fit_min_trade(plan_group_trades(current, targets, cash_in=cash, mode="deposits", threshold=threshold)[0], current, min_trade)
        if prices is not None:
            buys = whole_buys(buys, prices, cash, min_trade)
        after = {g: now.get(g, 0.0) + round(buys.get(g, 0.0), 2) for g in {*now, *targets}}
        total = sum(after.values())
        return total > 0 and all(abs(v / total * 100 - targets.get(g, 0.0)) <= threshold for g, v in after.items())

    def cents(x: float) -> float:
        return math.ceil(x * 100 - 1e-6) / 100

    low = high = cents(start)
    step = max(min_trade / 4, 1.0)
    for n in range(300):
        if works(high):
            break
        low, high = high, cents(high + step if n < 60 else high * 1.05)
    else:
        return start
    while high - low > 0.015:
        mid = cents((low + high) / 2)
        if mid >= high:
            break
        low, high = (low, mid) if works(mid) else (mid, high)
    return high


def _split_sale(values: list[float], amount: float, min_trade: float) -> list[float]:
    """How much to sell of each holding, taking them in the order given, so no sale is under `min_trade`.

    The full amount always comes first (it pays for the buys): when only small holdings are left to sell, or
    selling out of the whole group, a sale can still be smaller than the minimum.
    """
    def fill(allowed: list[bool]) -> list[float]:
        left, out = amount, []
        for v, ok in zip(values, allowed):
            out.append(min(left, v) if ok and left > 0.005 else 0.0)
            left -= out[-1]
        return out

    big = [v >= min_trade - 0.005 for v in values]
    if sum(v for v, ok in zip(values, big) if ok) < amount - 0.005:
        return fill([True] * len(values))
    out = fill(big)
    used = [i for i, x in enumerate(out) if x > 0.005]
    if not used or out[used[-1]] >= min_trade - 0.005:
        return out
    last, short = used[-1], min_trade - out[used[-1]]
    for i in reversed(used[:-1]):  # the last sale is too small: move some of an earlier one to it
        if out[i] - short >= min_trade:
            out[i] -= short
            out[last] = min_trade
            return out
    one = next((i for i, v in enumerate(values) if v >= amount - 0.005), None)  # or sell it all from one holding
    return [amount if i == one else 0.0 for i in range(len(values))] if one is not None else out


def _buy_note(tax_type: str, sym: str | None, price: float | None) -> str:
    base = {"roth": "Roth: future growth tax-free.", "traditional": "Traditional IRA: taxed when you withdraw."}.get(tax_type, "Taxable account buy.")
    if sym and not price:
        base += " No price on file: enter the dollar amount instead of shares."
    return base


def share_decimals(price: float) -> int:
    """How many decimals a share count needs so rounding it changes the amount by less than a cent: 4, or more for a coin like BTC."""
    return min(max(4, math.ceil(math.log10(price)) + 2), 8) if price > 0 else 4


def _row(account, label, action, sym, group, amt, price, gain, note, shares=None):
    if shares is None:
        shares = round(abs(amt) / price, share_decimals(price)) if price else None
    return {
        "Account": account,
        "Tax": label,
        "Action": action,
        "Symbol": sym,
        "Group": group,
        "Amount ($)": round(amt, 2),
        "Est. shares": shares,
        "Price": price,
        "Est. gain ($)": round(gain, 2) if gain is not None else None,
        "Note": note,
    }


def goal_progress(value: float, goal: float | None, goal_date: str | None, today: pd.Timestamp | None = None) -> dict:
    """Progress toward a savings goal, plus the monthly saving needed to hit it on time."""
    today = today or pd.Timestamp.today().normalize()
    out = {"value": value, "goal": goal, "pct": None, "remaining": None, "months_left": None, "per_month": None}
    if goal and goal > 0:
        out["pct"] = min(value / goal, 1.0)
        out["remaining"] = max(goal - value, 0.0)
        if goal_date is not None and not pd.isna(goal_date) and str(goal_date).strip():
            end = pd.Timestamp(goal_date)
            months = (end.year - today.year) * 12 + (end.month - today.month)
            out["months_left"] = months
            if months > 0:
                out["per_month"] = out["remaining"] / months
    return out

"""CSV parsing for holdings. Accepts this app's template and common broker export headers."""
from __future__ import annotations

import csv
import io
import re

import pandas as pd

from .words import count

ALIASES = {
    "account": ["account", "account name", "acct name", "account type", "account nickname", "account description",
                "account name number", "account name and number", "brokerage account"],
    "last_4": ["last 4", "last4", "last four", "account last 4", "account number", "account no", "acct number",
               "acct no", "account", "acct"],
    "symbol": ["symbol", "ticker", "ticker symbol", "instrument", "security symbol", "symbol cusip", "stock symbol"],
    "shares": ["shares", "quantity", "qty", "share quantity", "shares held", "units", "position", "share count"],
    "price": ["price", "last price", "current price", "market price", "close", "share price", "last", "price per share",
              "closing price", "last close", "mark", "unit price"],
    "avg_cost": ["avg cost", "average cost", "average price", "average cost basis", "avg cost basis", "cost basis per share",
                 "cost per share", "cost share", "price paid", "unit cost", "avg price", "average cost per share",
                 "avg cost per share", "purchase price"],
    "cost_total": ["cost basis total", "cost basis", "total cost", "total cost basis", "cost", "book value",
                   "adjusted cost basis"],
    "value": ["value", "market value", "mkt val", "equity", "total value", "current value", "position value",
              "market val", "mkt value", "total equity"],
    "group": ["group", "asset class", "category"],
}

# Header text inside parentheses is often the clearer name ("Mkt Val (Market Value)", "Qty (Quantity)").
_PLACEHOLDERS = {"", "--", "-", "—", "n/a", "na", "nan", "none", "null", "*"}
# Brokers label uninvested cash differently; all of these become CASH (the account's uninvested cash).
# Fidelity's core position shows as "CORE**" or "FCASH**"; money market funds with a real ticker
# (SPAXX, VMFXX...) stay holdings.
_CASH_LABELS = re.compile(r"^(cash( &| and)? (cash investments|sweep|money market|equivalents)|cash|core cash|money market|"
                          r"\$cash|usd|currency|cash balance|cash & sweep|brokerage cash|fcash|core(?=\*\*)|"
                          r"cash available|available cash|uninvested cash|cash held|settled cash|buying power)\b", re.I)
_SKIP_ROW = re.compile(r"(total|pending activity|subtotal|disclaimer|as of|brokerage services|^account\b)", re.I)
_OPTION = re.compile(r"^-?[A-Z.]{1,6}\s*\d{6}[CP]\d+(\.\d+)?$|\d.*\b(calls?|puts?|[CP])$|\b(calls?|puts?)\b.*\d", re.I)  # AAPL250117C200, AAPL 1/17/2025 200 Call
_SYMBOL_OK = re.compile(r"^[A-Z0-9][A-Z0-9.\-/ ]{0,11}$")

TEMPLATE = "account,last_4,symbol,shares,price,avg_cost,group\n" \
           "Brokerage,1234,VTI,10,280.50,210.00,US Stocks\n" \
           "Roth IRA,5678,VXUS,25,65.10,58.00,International Stocks\n" \
           "Savings,9012,SGOV,200,100.45,100.30,Cash Equivalents\n"


def _norm(text) -> str:
    """'Mkt Val ($)' -> 'mkt val'; 'last_4' -> 'last 4'. Case, $, #, %, punctuation and spacing are ignored."""
    s = re.sub(r"\([^)]*\)", " ", str(text)).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return s.strip()


def _header_keys(col) -> list[str]:
    keys = [_norm(col)]
    keys += [_norm(m) for m in re.findall(r"\(([^)]*)\)", str(col))]
    flat = re.sub(r"[^a-z0-9]+", " ", str(col).lower()).strip()  # parentheses kept, e.g. 'symbol cusip'
    keys.append(flat)
    return [k for k in keys if k]


_ALIAS_NORM = {key: [_norm(n) for n in names] for key, names in ALIASES.items()}


def _match_columns(columns) -> dict[str, str]:
    cols: dict[str, str] = {}
    keyed = [(c, _header_keys(c)) for c in columns]
    for key, names in _ALIAS_NORM.items():
        for n in names:  # earlier aliases win
            hit = next((c for c, ks in keyed if n in ks and c not in cols.values()), None)
            if hit is not None:
                cols[key] = hit
                break
    return cols


def _num(x):
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    s = str(x).strip()
    if s.lower() in _PLACEHOLDERS:
        return None
    s = re.sub(r"[,$%\s]", "", s)
    if s.startswith("(") and s.endswith(")"):
        s = "-" + s[1:-1]
    s = s.lstrip("+")
    try:
        return float(s)
    except ValueError:
        return None


def _find_header(rows: list[list[str]]) -> int:
    """Index of the real header row: brokers like Schwab put title lines above the table."""
    for i, row in enumerate(rows[:25]):
        cols = _match_columns([c for c in row if str(c).strip()])
        if "symbol" in cols and ("shares" in cols or "value" in cols):
            return i
    return 0


def split_account(text) -> tuple[str | None, str | None]:
    """'Roth IRA ••••1234', 'Brokerage (4321)', 'Brokerage-XXXX4321', 'X12345678' -> (name, last 4)."""
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return None, None
    s = str(text).strip()
    if s.endswith(".0"):
        s = s[:-2]
    m = re.match(r"^(.*?)[\s\-–—:#(\[|/]*(?:(?:acct|account|no\.?)\s*)?[x*•·.…]*\s*(\d{4,})\s*[)\]]?$", s, re.I)
    if not m:
        return (s or None), None
    name = re.sub(r"[\s\-–—:#(\[|/x*•·.…]+$", "", m.group(1), flags=re.I).strip() if m.group(1) else ""
    if len(name) <= 2:  # broker prefix such as Fidelity's "Z" in Z12345678
        name = ""
    return (name or None), normalize_last4(m.group(2))


# A broker's transaction history also has tickers and share counts, but they're trades, not what's owned.
_DAY_COLUMNS = {_norm(x) for x in ("date", "activity date", "trade date", "transaction date", "run date", "process date", "settle date",
                                   "settlement date", "timestamp")}
_ACTION_COLUMNS = {_norm(x) for x in ("action", "trans code", "transaction type", "transaction", "activity type", "activity")}
_ACTIONS = re.compile(r"\b(buy|sell|bought|sold|reinvest\w*|dividends?|deposit|withdrawal|interest)\b", re.I)


def is_transactions(header, rows=()) -> bool:
    """Whether a table is a transaction history: a date column, and one saying what was done in each row."""
    keys = [_header_keys(c) for c in header]
    if not any(_DAY_COLUMNS & set(k) for k in keys):
        return False
    if any(_ACTION_COLUMNS & set(k) for k in keys):
        return True
    kinds = [i for i, k in enumerate(keys) if {"type", "side"} & set(k)]  # "type" can also be Stock or Cash
    return any(_ACTIONS.search(str(r[i])) for r in rows for i in kinds if i < len(r))


def parse_holdings_csv(data: bytes | str) -> tuple[pd.DataFrame, list[str]]:
    """Return (rows with account/last_4/symbol/shares/price/avg_cost/group, warnings)."""
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:  # older Windows exports
            text = data.decode("cp1252", errors="replace")
    else:
        text = data
    text = text.lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(text)))
    rows = [r for r in rows if any(str(c).strip() for c in r)]
    if not rows:
        raise ValueError("The CSV is empty.")
    h = _find_header(rows)
    heads = {str(c).strip().lower() for c in rows[h]}
    if {"date", "type", "amount"} <= heads and ("shares" not in _match_columns(rows[h]) or "realized_gain" in heads):
        raise ValueError("This is an activity file, not holdings.")
    if is_transactions(rows[h], rows[h + 1:]):
        raise ValueError("This looks like a list of transactions, not holdings: it has a date and an action for each row. "
                         "Nothing was imported. Export your positions (or holdings) from the broker instead.")
    header = [str(c).strip() for c in rows[h]]
    width = len(header)
    body = [(r + [""] * width)[:width] for r in rows[h + 1:]]
    raw = pd.DataFrame(body, columns=[c or f"col{i}" for i, c in enumerate(header)], dtype=str)
    raw = raw.loc[:, ~raw.columns.duplicated()]
    cols = _match_columns(raw.columns)
    warnings: list[str] = []
    if "symbol" not in cols or ("shares" not in cols and "value" not in cols):
        raise ValueError("The CSV needs at least a symbol and a shares (or quantity) column.")
    if h:
        warnings.append(f"Skipped {count(h, 'line')} above the column headers.")

    label = raw[cols["symbol"]].fillna("").astype(str).str.strip()
    sym = label.str.upper().str.replace(r"[*\s]+$", "", regex=True).str.replace(r"^[*\s]+", "", regex=True)
    is_cash = label.map(lambda x: bool(_CASH_LABELS.match(x.strip()))) & ~sym.isin(["SPAXX", "FDRXX"])
    sym = sym.where(~is_cash, "CASH")
    df = pd.DataFrame({"symbol": sym})

    acct_name = raw[cols["account"]] if "account" in cols else None
    last4 = raw[cols["last_4"]].map(normalize_last4) if "last_4" in cols else None
    if acct_name is not None:
        split = acct_name.map(split_account)
        names = split.map(lambda t: t[0])
        found = split.map(lambda t: t[1])
        if last4 is None and found.notna().any():
            last4 = found
            df["account"] = names
        else:
            df["account"] = acct_name.fillna("").str.strip().replace("", None)
    else:
        df["account"] = None
    if acct_name is None and last4 is None and h:
        title = " ".join(" ".join(r) for r in rows[:h])
        m = re.search(r"(?:\.{2,}|[x*•]{2,}|#)\s*(\d{4,})", title, re.I)
        if m:
            last4 = pd.Series([normalize_last4(m.group(1))] * len(raw), index=raw.index)
            warnings.append(f"Account ending {last4.iloc[0]} was read from the title line above the table.")
    df["last_4"] = last4 if last4 is not None else None

    shares = raw[cols["shares"]].map(_num) if "shares" in cols else pd.Series([None] * len(raw), dtype=object)
    value = raw[cols["value"]].map(_num) if "value" in cols else None
    price = raw[cols["price"]].map(_num) if "price" in cols else None
    if value is not None:  # cash rows and money market funds ($1 price, tickers ending in XX) often show only a value
        money_mkt = sym.str.match(r"^[A-Z]{3}XX$") & shares.isna()
        shares = shares.where(~((is_cash | money_mkt) & shares.isna()), value)
        if price is not None:
            price = price.where(~(money_mkt & price.isna()), 1.0)
    df["shares"] = pd.to_numeric(shares, errors="coerce")
    if price is not None:
        df["price"] = price
        if value is not None:
            fill = df["price"].isna() & df["shares"].fillna(0).ne(0)
            df.loc[fill, "price"] = value[fill] / df.loc[fill, "shares"]
    elif value is not None:
        df["price"] = value / df["shares"].replace(0, float("nan"))
        warnings.append("No price column: price was worked out from market value / shares.")
    else:
        df["price"] = None
        warnings.append("No price column: tickers you already have keep their price. For new ones, enter it or use Refresh prices.")
    if value is not None:  # cash rows: use the dollar value, so a missing or odd price can't skew it
        cash_val = value.where(value.notna(), df["shares"] * df["price"].fillna(1.0))
        df.loc[is_cash, "shares"] = cash_val[is_cash]
        df.loc[is_cash, "price"] = 1.0
    df["avg_cost"] = raw[cols["avg_cost"]].map(_num) if "avg_cost" in cols else None
    if "cost_total" in cols:
        total = raw[cols["cost_total"]].map(_num)
        per = total / df["shares"].replace(0, float("nan"))
        if "avg_cost" in cols:
            df["avg_cost"] = df["avg_cost"].where(df["avg_cost"].notna(), per)
        else:
            df["avg_cost"] = per
    df["group"] = raw[cols["group"]].fillna("").str.strip().replace("", None) if "group" in cols else None

    options = ~is_cash & label.map(lambda x: bool(_OPTION.search(x.strip())))
    junk = ~is_cash & ~options & (label.map(lambda x: bool(_SKIP_ROW.search(x))) | ~sym.map(lambda x: bool(_SYMBOL_OK.match(x))))
    junk_named = junk & sym.ne("")
    bad = ~junk & ~options & (df["shares"].isna() | sym.eq(""))
    if junk_named.any():
        warnings.append(f"Skipped {count(int(junk_named.sum()), 'total, pending or note row')}.")
    if bad.any():
        warnings.append(f"Skipped {count(int(bad.sum()), 'row')} without a symbol or share count.")
    if options.any():
        n = int(options.sum())
        warnings.append(f"Left out {n} option{'s' if n > 1 else ''} (calls or puts): options can't be tracked here.")
    shorted = ~junk & ~options & ~bad & ~is_cash & (df["shares"] < 0)
    if shorted.any():
        short = sorted(set(sym[shorted]))
        warnings.append(f"Left out {', '.join(short[:8])}{' and more' if len(short) > 8 else ''}: a negative number of shares (a short position) can't be tracked here.")
    keep = ~junk & ~options & ~bad & ~shorted
    return df[keep].reset_index(drop=True), warnings


def normalize_last4(x) -> str | None:
    """'...1234', 'xxxx1234', 1234.0 or a full number -> '1234'. Restores leading zeros Excel drops."""
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    s = str(x).strip()
    if s.endswith(".0"):
        s = s[:-2]
    digits = "".join(ch for ch in s if ch.isdigit())
    if not digits:
        return None
    return digits[-4:].zfill(4)


def source_label(row) -> str | None:
    """How the file named a row's account, e.g. 'Roth IRA (5678)', 'ending 5678' or 'Coinbase'."""
    name = row.get("account")
    name = str(name).strip() if name is not None and pd.notna(name) and str(name).strip() else ""
    l4 = row.get("last_4")
    l4 = str(l4).strip() if l4 is not None and pd.notna(l4) and str(l4).strip() else ""
    return (f"{name} ({l4})" if name and l4 else name or (f"ending {l4}" if l4 else "")) or None


def resolve_accounts(rows: pd.DataFrame, accounts: pd.DataFrame, default_id: int,
                     links: dict[str, int] | None = None) -> tuple[pd.Series, list[str]]:
    """Map each CSV row to an account id.

    `account` is matched to the account name (case-insensitive), `last_4` to the account's last 4 digits.
    last_4 wins when both are given; a row whose name and last 4 point at different accounts gets None.
    Rows with neither go to `default_id`. A row that matches neither way goes to the account its file name
    was linked to earlier (`links`: lower-case source label -> account id), if any; otherwise it gets None.
    """
    links = links or {}
    valid = set(int(i) for i in accounts["id"])
    by_name = {str(n).strip().lower(): int(i) for n, i in zip(accounts["name"], accounts["id"])}
    by_last4, numbered = {}, set()
    for num, i in zip(accounts["number"], accounts["id"]):
        k = normalize_last4(num)
        if k:
            by_last4[k] = int(i)
            numbered.add(int(i))
    ids, warns = [], []
    unknown_names, unknown_l4, conflicts, name_fallback = set(), set(), set(), set()
    for r in rows.to_dict("records"):
        name = r.get("account")
        name = str(name).strip() if name is not None and pd.notna(name) and str(name).strip() else None
        l4 = r.get("last_4") if r.get("last_4") is not None and pd.notna(r.get("last_4")) else None
        id_name = by_name.get(name.lower()) if name else None
        id_l4 = by_last4.get(l4) if l4 else None
        if name is None and l4 is None:
            ids.append(default_id)
        elif l4 and id_l4 is not None:
            if name and id_name is not None and id_name != id_l4:
                linked = links.get((source_label(r) or "").lower())
                if linked in valid:  # you sorted this name before: that choice decides
                    ids.append(linked)
                    continue
                conflicts.add(f"{name} / {l4}")
                ids.append(None)
            else:
                ids.append(id_l4)
        elif id_name is not None and not (l4 and id_name in numbered):  # a different last 4: another account
            if l4:
                name_fallback.add(f"{name} ({l4})")
            ids.append(id_name)
        elif links.get((source_label(r) or "").lower()) in valid:
            ids.append(links[source_label(r).lower()])
        else:
            if l4:
                unknown_l4.add(l4)
            elif name:
                unknown_names.add(name)
            ids.append(None)
    if unknown_l4:
        warns.append("No account ends in " + ", ".join(sorted(unknown_l4)) + ". Those rows are kept with no account in [Settings > Accounts](?go=settings-accounts--pending), "
                     "where you can move them once the account has its last 4.")
    if unknown_names:
        warns.append("No account is named " + ", ".join(sorted(unknown_names)) + ". Those rows are kept with no account in "
                     "[Settings > Accounts](?go=settings-accounts--pending).")
    if conflicts:
        warns.append("Account name and last 4 point at different accounts for: " + ", ".join(sorted(conflicts))
                     + ". Those rows are kept with no account in [Settings > Accounts](?go=settings-accounts--pending).")
    if name_fallback:
        warns.append("Matched by name only because no account has these last 4 yet: " + ", ".join(sorted(name_fallback))
                     + ". Add the last 4 in [Settings > Accounts](?go=settings-accounts) to match by number.")
    return pd.Series(ids, index=rows.index, dtype=object), warns

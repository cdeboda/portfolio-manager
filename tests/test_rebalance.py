import pandas as pd
import pytest

from core import db
from core.importer import parse_holdings_csv, resolve_accounts
from core.rebalance import (
    allocation_table,
    blended_targets,
    current_by_group,
    by_ticker,
    cash_needed,
    goal_progress,
    plan_group_trades,
    rollup_ticker_targets,
    symbol_trades,
    values_after,
)

TARGETS = {"US Stocks": 60, "International Stocks": 30, "Bonds": 10}


def holdings(rows):
    df = pd.DataFrame(rows, columns=["symbol", "group", "shares", "price", "avg_cost"])
    df["value"] = df["shares"] * df["price"]
    return df


def test_allocation_and_drift():
    cur = pd.Series({"US Stocks": 7000.0, "International Stocks": 2000.0, "Bonds": 1000.0})
    t = allocation_table(cur, TARGETS, threshold=5).set_index("Group")
    assert t.loc["US Stocks", "Drift (pts)"] == pytest.approx(10)
    assert t.loc["US Stocks", "Out of band"]
    assert not t.loc["Bonds", "Out of band"]


def test_full_rebalance_balances_and_hits_target():
    cur = pd.Series({"US Stocks": 7000.0, "International Stocks": 2000.0, "Bonds": 1000.0})
    ch, _ = plan_group_trades(cur, TARGETS, mode="full", threshold=5)
    assert sum(ch.values()) == pytest.approx(0)
    assert ch["US Stocks"] == pytest.approx(-1000)
    assert ch["International Stocks"] == pytest.approx(1000)


def test_within_band_no_trades():
    cur = pd.Series({"US Stocks": 6200.0, "International Stocks": 2900.0, "Bonds": 900.0})
    ch, why = plan_group_trades(cur, TARGETS, mode="full", threshold=5)
    assert ch == {}
    assert "within" in why


def test_suggestion_names_tickers_or_groups():
    cur = pd.Series({"VOO": 60.0, "BND": 40.0})
    assert plan_group_trades(cur, {"VOO": 60, "BND": 40}, unit="ticker")[1].startswith("Every ticker is within")
    assert plan_group_trades(cur, {"VOO": 60, "BND": 40})[1].startswith("Every group is within")


def test_deposits_only_never_sells_and_spends_exactly_deposit():
    cur = pd.Series({"US Stocks": 7000.0, "International Stocks": 2000.0, "Bonds": 1000.0})
    ch, _ = plan_group_trades(cur, TARGETS, mode="deposits", cash_in=500)
    assert all(v >= 0 for v in ch.values())
    assert sum(ch.values()) == pytest.approx(500)
    assert "US Stocks" not in ch  # overweight group gets nothing
    assert set(ch) == {"International Stocks"}  # over 5 points below target, so it comes before Bonds, which is 0.5 below
    ch, _ = plan_group_trades(cur, TARGETS, mode="deposits", cash_in=500, threshold=25)
    assert ch["International Stocks"] > ch["Bonds"] > 0  # all inside the band: by how far below target they are


def test_deposits_only_large_deposit_reaches_target():
    cur = pd.Series({"US Stocks": 7000.0, "International Stocks": 2000.0, "Bonds": 1000.0})
    ch, _ = plan_group_trades(cur, TARGETS, mode="deposits", cash_in=5000)
    after = {g: cur.get(g, 0) + ch.get(g, 0) for g in TARGETS}
    assert sum(ch.values()) == pytest.approx(5000)
    assert after["International Stocks"] / 15000 == pytest.approx(0.3, abs=1e-9)


def test_cash_only_counts_when_added():
    cur = current_by_group(holdings([("VTI", "US Stocks", 10, 100, None), ("BND", "Bonds", 10, 100, None)]))
    t = {"US Stocks": 50, "Bonds": 50}
    ch, why = plan_group_trades(cur, t, mode="deposits")
    assert ch == {} and "Cash to add" in why
    ch, _ = plan_group_trades(cur, t, mode="deposits", cash_in=1000)
    assert ch == {"US Stocks": pytest.approx(500), "Bonds": pytest.approx(500)}


def test_full_rebalance_with_cash_in_nets_to_cash_in():
    cur = pd.Series({"US Stocks": 7000.0, "Bonds": 3000.0})
    ch, _ = plan_group_trades(cur, {"US Stocks": 50, "Bonds": 50}, mode="full", cash_in=2000)
    assert sum(ch.values()) == pytest.approx(2000)
    assert ch["US Stocks"] == pytest.approx(-1000) and ch["Bonds"] == pytest.approx(3000)


def test_targets_must_sum_to_100():
    ch, why = plan_group_trades(pd.Series({"US Stocks": 1.0}), {"US Stocks": 90})
    assert ch == {} and "100" in why


def test_taxable_sells_lowest_gain_first_and_labels():
    h = holdings([
        ("VTI", "US Stocks", 10, 100, 50),   # big gain
        ("ITOT", "US Stocks", 10, 100, 110),  # loss
    ])
    tr = symbol_trades({"US Stocks": -500}, h, account="Brokerage", tax_type="taxable", preferred={})
    assert list(tr["Symbol"]) == ["ITOT"]
    assert tr["Tax"].iloc[0] == "Taxable"
    assert tr["Est. gain ($)"].iloc[0] == pytest.approx(-50)


def test_roth_label_and_preferred_buy():
    h = holdings([("VXUS", "International Stocks", 10, 60, None)])
    tr = symbol_trades({"International Stocks": 300}, h, account="Roth IRA", tax_type="roth",
                       preferred={"International Stocks": "IXUS"})
    assert tr.iloc[0]["Symbol"] == "IXUS" and tr.iloc[0]["Tax"] == "Roth"


def test_buy_without_a_preferred_ticker_uses_the_largest_holding():
    h = holdings([("IAU", "Commodities", 1, 50, None), ("GLD", "Commodities", 5, 200, None)])
    for unset in (None, float("nan"), ""):  # an empty preferred ticker arrives from the db as NaN
        tr = symbol_trades({"Commodities": 400}, h, account="A", tax_type="taxable", preferred={"Commodities": unset})
        assert tr.iloc[0]["Symbol"] == "GLD" and tr.iloc[0]["Est. shares"] == 2


def test_min_trade_filter():
    h = holdings([("VTI", "US Stocks", 10, 100, None)])
    tr = symbol_trades({"US Stocks": 10}, h, account="x", tax_type="roth", preferred={}, min_trade=25)
    assert tr.empty


def test_blended_targets():
    b = blended_targets([(3000, {"US Stocks": 100}), (1000, {"Bonds": 100})])
    assert b == {"US Stocks": 75, "Bonds": 25}


def test_goal_progress():
    gp = goal_progress(20000, 50000, "2028-06-01", today=pd.Timestamp("2026-12-01"))
    assert gp["remaining"] == 30000 and gp["months_left"] == 18
    assert gp["per_month"] == pytest.approx(30000 / 18)


def test_csv_aliases():
    csv = "Account Number,Symbol,Quantity,Last Price,Average Cost\n...9012,sgov,\"1,000\",$100.40,$100.10\n"
    df, warns = parse_holdings_csv(csv)
    assert df.loc[0, "symbol"] == "SGOV" and df.loc[0, "shares"] == 1000 and df.loc[0, "price"] == 100.40
    assert df.loc[0, "last_4"] == "9012" and df.loc[0, "account"] is None
    assert not warns


ACCTS = pd.DataFrame({"id": [1, 2, 3], "name": ["Brokerage", "Roth IRA", "Savings"],
                      "number": ["1234", None, "9012"]})


def test_account_and_last4_columns():
    csv = ("account,last_4,symbol,shares\n"
           "brokerage,,VTI,1\n"          # name only
           ",9012,SGOV,1\n"                # last 4 only
           "Savings,9012,SGOV,2\n"   # both agree
           "Roth IRA,1234,VXUS,1\n"        # conflict -> skipped
           "Roth IRA,9999,VXUS,1\n"        # unknown last 4, name fallback
           "Brokerage 2,,QQQ,1\n"          # unknown name -> skipped
           ",,BND,1\n")                    # neither -> default
    df, _ = parse_holdings_csv(csv)
    ids, warns = resolve_accounts(df, ACCTS, default_id=1)
    assert list(ids) == [1, 3, 3, None, 2, None, 1]
    assert len(warns) == 3


def test_last4_leading_zero_restored():
    df, _ = parse_holdings_csv("last_4,symbol,shares\n42,VTI,1\n")
    assert df.loc[0, "last_4"] == "0042"


def test_db_roundtrip_and_9012_excluded(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "t.db"))
    db.init_db()
    accts = db.accounts_df()
    savings = accts[accts["number"] == "9012"].iloc[0]
    assert savings["excluded"] == 1
    db.replace_holdings(int(savings["id"]), pd.DataFrame([{"symbol": "sgov", "shares": 10, "price": 100}]))
    h = db.holdings_df(int(savings["id"]))
    assert h.loc[0, "group"] == "Cash Equivalents" and h.loc[0, "value"] == 1000
    db.save_targets("acct:1", {"US Stocks": 100, "Bonds": 0})
    assert db.get_targets("acct:1") == {"US Stocks": 100}


def test_ticker_targets_rebalance():
    h = by_ticker(holdings([("VTI", "US Stocks", 10, 100, 80), ("VOO", "US Stocks", 10, 100, 90),
                            ("OLD", "US Stocks", 5, 100, 120)]))
    cur = current_by_group(h)
    ch, _ = plan_group_trades(cur, {"VTI": 60, "VOO": 30, "SCHD": 10}, mode="full", threshold=5)
    assert ch["OLD"] == pytest.approx(-500)          # not in targets -> sold
    assert ch["SCHD"] == pytest.approx(250)          # new ticker bought
    tr = symbol_trades(ch, h, account="Roth IRA", tax_type="roth", preferred={"VTI": "VTI", "VOO": "VOO", "SCHD": "SCHD"})
    assert {"OLD", "SCHD"} <= set(tr["Symbol"])
    assert tr.loc[tr["Symbol"] == "OLD", "Action"].iloc[0] == "SELL"
    assert tr.loc[tr["Symbol"] == "SCHD", "Action"].iloc[0] == "BUY"


def test_rollup_ticker_targets():
    r = rollup_ticker_targets({"VTI": 50, "VOO": 20, "VXUS": 30},
                              {"VTI": "US Stocks", "VOO": "US Stocks"})
    assert r == {"US Stocks": 70, "Unassigned": 30}


def test_migration_and_ticker_targets(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    import re
    old_schema = re.sub(r",\n    target_by .*?(?=\n\);)", "", db.SCHEMA, count=1, flags=re.S)
    assert old_schema != db.SCHEMA and "tax_deferred" not in old_schema
    con = sqlite3.connect(path); con.executescript(old_schema)
    con.execute("INSERT INTO accounts(name, tax_type) VALUES ('My Roth', 'roth')"); con.commit(); con.close()
    monkeypatch.setenv("PORTFOLIO_DB", str(path))
    db.init_db()
    a = db.accounts_df()
    assert list(a["name"]) == ["My Roth"] and a.loc[0, "target_by"] == "group"   # data kept, column added
    db.set_target_by(1, "ticker")
    db.save_ticker_targets("acct:1", {"vti": 90, "cash": 10, "": 5, "X": 0})
    assert db.get_ticker_targets("acct:1") == {"VTI": 90}
    assert db.accounts_df().loc[0, "target_by"] == "ticker"


from core.classify import category_to_group, suggest_groups


@pytest.mark.parametrize("cat,qt,country,expected", [
    ("Large Blend", "ETF", None, "US Stocks"),
    ("Foreign Large Blend", "ETF", None, "International Stocks"),
    ("Diversified Emerging Mkts", "MUTUALFUND", None, "International Stocks"),
    ("Intermediate Core Bond", "ETF", None, "Bonds"),
    ("World Bond-USD Hedged", "ETF", None, "Bonds"),
    ("Ultrashort Bond", "ETF", None, "Cash Equivalents"),
    (None, "MONEYMARKET", None, "Cash Equivalents"),
    (None, "EQUITY", "United States", "US Stocks"),
    (None, "EQUITY", "Taiwan", "International Stocks"),
    ("Digital Assets", "ETF", None, "Crypto"),
    ("Commodities Focused", "ETF", None, "Commodities"),
    ("Commodities Broad Basket", "ETF", None, "Commodities"),
    ("Equity Precious Metals", "ETF", None, "Commodities"),
    (None, "CRYPTOCURRENCY", None, "Crypto"),
    ("Moderate Allocation", "MUTUALFUND", None, None),
    (None, "ETF", None, None),
])
def test_category_to_group(cat, qt, country, expected):
    assert category_to_group(cat, qt, country) == expected


def test_suggest_groups_builtin_then_yahoo():
    calls = []

    def fake(sym):
        calls.append(sym)
        return {"AAPL": {"quoteType": "EQUITY", "country": "United States", "longName": "Apple Inc."},
                "XYZW": None}.get(sym)

    rows = {r["Ticker"]: r for r in suggest_groups(["vti", "SGOV", "AAPL", "XYZW"], fetch=fake)}
    assert rows["VTI"]["Suggested group"] == "US Stocks" and rows["VTI"]["Source"] == "Built-in list"
    assert rows["SGOV"]["Suggested group"] == "Cash Equivalents"
    assert suggest_groups(["IBIT"], fetch=fake)[0]["Suggested group"] == "Crypto"
    assert suggest_groups(["IAU"], fetch=fake)[0]["Suggested group"] == "Commodities"
    assert rows["AAPL"]["Suggested group"] == "US Stocks" and rows["AAPL"]["Name"] == "Apple Inc."
    assert rows["XYZW"]["Suggested group"] is None
    assert calls == ["AAPL", "XYZW"]  # built-in tickers have a name and group, so no internet needed
    assert rows["VTI"]["Name"]
    offline = suggest_groups(["AAPL"], use_internet=False, fetch=fake)
    assert offline[0]["Suggested group"] is None and len(calls) == 2


def test_cash_rows_become_account_cash(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "c.db"))
    db.init_db()
    df = pd.DataFrame([
        {"symbol": "VOO", "shares": 2, "price": 500, "avg_cost": 400},
        {"symbol": "CASH", "shares": 1946.26, "price": 1, "avg_cost": None},
    ])
    db.replace_holdings(2, df)
    assert list(db.holdings_df(2)["symbol"]) == ["VOO"]
    assert db.accounts_df().set_index("id").loc[2, "cash"] == pytest.approx(1946.26)
    db.save_symbol_groups(pd.DataFrame([{"symbol": "CASH", "group": "Cash"}]))
    assert "CASH" not in set(db.symbol_groups_df()["symbol"])
    # no CASH row in a later import leaves cash alone
    db.replace_holdings(2, df.iloc[:1])
    assert db.accounts_df().set_index("id").loc[2, "cash"] == pytest.approx(1946.26)


def test_migration_moves_old_cash_holding(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "m.db"))
    db.init_db()
    with db.connect() as c:  # the way the older version stored it
        c.execute("INSERT INTO holdings(account_id, symbol, shares, price) VALUES (2, 'CASH', 100, 1)")
        c.execute("INSERT INTO holdings(account_id, symbol, shares, price) VALUES (2, 'VOO', 1, 500)")
        c.execute("UPDATE accounts SET cash = 5 WHERE id = 2")
        c.execute("INSERT INTO ticker_targets VALUES ('acct:2', 'CASH', 5), ('acct:2', 'Cash', 5), ('acct:2', 'VOO', 90)")
    db.init_db()
    assert list(db.holdings_df(2)["symbol"]) == ["VOO"]
    assert db.accounts_df().set_index("id").loc[2, "cash"] == pytest.approx(105)
    assert db.get_ticker_targets("acct:2") == {"VOO": 90}


def test_cash_v2_migration(tmp_path, monkeypatch):
    path = tmp_path / "v1.db"
    monkeypatch.setenv("PORTFOLIO_DB", str(path))
    db.init_db()
    with db.connect() as c:  # simulate a database from before this change
        c.execute("DELETE FROM settings WHERE key = 'cash_v2'")
        c.execute("UPDATE groups SET name = 'Cash' WHERE name = 'Cash Equivalents'")
        c.execute("INSERT INTO targets VALUES ('acct:1', 'US Stocks', 90), ('acct:1', 'Cash', 10)")
        c.execute("INSERT INTO ticker_targets VALUES ('acct:2', 'VOO', 95), ('acct:2', 'Cash', 5)")
    db.init_db()
    assert db.get_targets("acct:1") == {"US Stocks": 90}
    assert db.get_ticker_targets("acct:2") == {"VOO": 95}
    assert "Cash" not in set(db.groups_df()["name"]) and "Cash Equivalents" in set(db.groups_df()["name"])
    assert dict(zip(db.symbol_groups_df()["symbol"], db.symbol_groups_df()["group"]))["SGOV"] == "Cash Equivalents"
    db.init_db()  # runs once only
    db.save_targets("acct:1", {"US Stocks": 90, "Cash Equivalents": 10})
    db.init_db()
    assert db.get_targets("acct:1") == {"US Stocks": 90, "Cash Equivalents": 10}


def test_every_builtin_ticker_has_a_name():
    from core.classify import BUILTIN
    from core.fund_names import NAMES
    assert set(BUILTIN) <= set(NAMES) and all(NAMES[t] for t in BUILTIN)


def test_yahoo_fills_only_missing_values(monkeypatch):
    import core.classify as cl
    monkeypatch.setitem(cl.BUILTIN, "NEWX", "US Stocks")      # group known, name missing
    fake = lambda s: {"quoteType": "ETF", "category": "Foreign Large Blend", "longName": "New Fund X"}
    r = cl.suggest_groups(["NEWX"], fetch=fake)[0]
    assert r["Name"] == "New Fund X" and r["Suggested group"] == "US Stocks"   # built-in group kept
    assert r["Source"] == "Built-in list + Yahoo: name"


def test_after_trades_preview():
    h = holdings([("VTI", "US Stocks", 70, 100, None), ("BND", "Bonds", 30, 100, None)])
    cur = current_by_group(h)
    t = {"US Stocks": 50, "Bonds": 50}
    ch, _ = plan_group_trades(cur, t, mode="full", cash_in=1000)
    tr = symbol_trades(ch, h, account="x", tax_type="roth", preferred={})
    after = values_after(cur, tr)
    tbl = allocation_table(cur, t, 5, after=after).set_index("Group")
    assert tbl.loc["US Stocks", "After trades %"] == pytest.approx(50)
    assert tbl.loc["Bonds", "After drift (pts)"] == pytest.approx(0)
    assert after.sum() == pytest.approx(11000)


def test_refresh_prices(tmp_path, monkeypatch):
    from core.prices import prices_as_of, refresh_prices
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    db.replace_holdings(1, pd.DataFrame([{"symbol": "VTI", "shares": 1, "price": 100},
                                         {"symbol": "ZZZZ", "shares": 1, "price": 5}]))
    assert prices_as_of().startswith("Prices: from your last import")
    res = refresh_prices(fetch=lambda s: {"VTI": 123.45}.get(s))
    assert res["updated"] == 1 and res["failed"] == ["ZZZZ"] and res["error"] is None
    h = db.holdings_df(1).set_index("symbol")
    assert h.loc["VTI", "price"] == 123.45 and h.loc["ZZZZ", "price"] == 5
    assert prices_as_of().startswith("Prices as of ") and "Yahoo Finance" in prices_as_of()
    bad = refresh_prices(fetch=lambda s: None)
    assert bad["updated"] == 0 and bad["error"]


def test_prices_give_up_soon_when_yahoo_cannot_be_reached(tmp_path, monkeypatch):
    from core import prices
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    db.replace_holdings(1, pd.DataFrame([{"symbol": f"T{i}", "shares": 1, "price": 5} for i in range(20)]))
    asked, single = [], {}
    monkeypatch.setattr(prices, "yf_setup", lambda: object())
    monkeypatch.setattr(prices, "_batch_last_close", lambda yf, ids: {})
    monkeypatch.setattr(prices, "_fetch_last_price", lambda yf, s: asked.append(s) or single.get(s))
    res = prices.refresh_prices()
    assert len(asked) == 3 and res["error"] and len(res["failed"]) == 20
    single["T1"] = 6.0  # only the batch fails: every ticker is still looked up
    asked.clear()
    res = prices.refresh_prices()
    assert len(asked) == 20 and res["updated"] == 1
    monkeypatch.setattr(prices, "_batch_last_close", lambda yf, ids: {"T0": 5.5})
    asked.clear()
    assert prices.refresh_prices()["updated"] == 2 and len(asked) == 19


def test_cash_needed_reaches_targets_without_selling():
    cur = pd.Series({"US Stocks": 7000.0, "Bonds": 3000.0})
    t = {"US Stocks": 50, "Bonds": 50}
    n = cash_needed(cur, t, threshold=5)
    assert n["exact"] == pytest.approx(4000)                 # 14,000 total -> 7,000 / 7,000
    assert n["in_band"] == pytest.approx(7000 / 0.55 - 10000)
    ch, _ = plan_group_trades(cur, t, mode="deposits", cash_in=n["exact"])
    assert ch == {"Bonds": pytest.approx(4000)}
    n0 = cash_needed(pd.Series({"US Stocks": 9000.0, "OLD": 1000.0}), {"US Stocks": 100}, threshold=5)
    assert n0["exact"] == 0 and n0["blocked"] == ["OLD"] and n0["in_band"] == pytest.approx(10000)


def test_sector_weights_from_yahoo():
    from core.sectors import weights_from_yahoo
    assert weights_from_yahoo({"quoteType": "EQUITY", "sector": "Technology"}, None, None) == {"Technology": 1.0}
    assert weights_from_yahoo({"quoteType": "EQUITY"}, None, None) == {}
    w = weights_from_yahoo({"quoteType": "MUTUALFUND"},
                           {"technology": 0.5, "healthcare": 0.5},
                           {"stockPosition": 0.6, "bondPosition": 0.38, "cashPosition": 0.02})
    assert w == pytest.approx({"Technology": 0.3, "Health Care": 0.3, "Bonds": 0.38, "Cash Equivalents": 0.02})


def test_sector_exposure_and_refresh(tmp_path, monkeypatch):
    from core import sectors
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "s.db"))
    db.init_db()
    h = pd.DataFrame({"symbol": ["VOO", "NVDA", "BND", "XYZ"], "group": ["US Stocks", "US Stocks", "Bonds", "US Stocks"],
                      "value": [10000.0, 3000.0, 2000.0, 500.0], "account_id": [1, 1, 1, 1]})
    data = {"VOO": {"Technology": 0.33, "Financials": 0.67}, "NVDA": {"Technology": 1.0}, "XYZ": {}}
    res = sectors.refresh(["VOO", "NVDA", "XYZ"], fetch=lambda s: data.get(s))
    assert res["updated"] == 3 and res["missing"] == ["XYZ"]
    assert sectors.symbols_needing_data(h) == []          # XYZ saved as empty: no endless re-asking
    summ = sectors.summary(sectors.exposure(h, sectors.load_weights())).set_index("Sector")
    assert summ.loc["Technology", "Value"] == pytest.approx(3300 + 3000)
    assert summ.loc["Bonds", "Value"] == 2000 and summ.loc["Unknown", "Value"] == 500
    assert summ["%"].sum() == pytest.approx(100)
    assert summ.loc["Technology", "Biggest contributors"].startswith("VOO $3.3k, NVDA $3.0k")
    off = sectors.refresh(["VOO"], fetch=lambda s: None)
    assert off["error"] and sectors.load_weights()["VOO"]  # offline keeps saved data
    gone = sectors.refresh(["VOO", "NVDA"], fetch=lambda s: {"VOO": {"Unknown": 0.99, "Cash Equivalents": 0.01}, "NVDA": {}}[s])
    assert gone["missing"] == ["VOO", "NVDA"] and not gone["error"]  # so does an answer without sectors
    assert sectors.load_weights()["VOO"] == data["VOO"] and sectors.load_weights()["NVDA"] == data["NVDA"]


def test_broker_headers_schwab_style():
    csv = ('"Positions for account Brokerage ...4321 as of 09:41 PM ET"\n""\n'
           '"Symbol","Description","Qty (Quantity)","Price","Mkt Val (Market Value)","Cost Basis"\n'
           '"VTI","VANGUARD","10","$280.50","$2,805.00","$2,100.00"\n'
           '"AAPL","APPLE","5","N/A","$1,000.00","--"\n'
           '"Cash & Cash Investments","--","--","--","$512.34","--"\n'
           '"Account Total","--","--","--","$4,317.34","$2,100.00"\n')
    df, warns = parse_holdings_csv(csv)
    assert list(df["symbol"]) == ["VTI", "AAPL", "CASH"]
    assert set(df["last_4"]) == {"4321"}
    vti = df.iloc[0]
    assert vti["avg_cost"] == 210.0 and vti["price"] == 280.5
    assert df.iloc[1]["price"] == 200.0  # from market value / shares
    assert df.iloc[2]["shares"] * df.iloc[2]["price"] == 512.34
    assert any("title line" in w for w in warns)


def test_broker_headers_fidelity_style():
    csv = ("Account Number,Account Name,Symbol,Description,Quantity,Last Price,Current Value,Cost Basis Total,"
           "Average Cost Basis\n"
           "Z12344321,Brokerage,SPAXX**,MONEY MARKET,,,$1234.56,,\n"
           "Z12344321,Brokerage,FXAIX,500 INDEX,12.5,$210.00,$2625.00,$2000.00,\n"
           "Z12344321,Brokerage,Pending Activity,,,,$-50.00,,\n\n"
           '"The data and information in this spreadsheet is provided to you solely for your use"\n')
    df, _ = parse_holdings_csv(csv)
    assert list(df["symbol"]) == ["SPAXX", "FXAIX"]
    assert list(df["last_4"]) == ["4321", "4321"] and list(df["account"]) == ["Brokerage", "Brokerage"]
    assert df.iloc[0]["shares"] == 1234.56 and df.iloc[0]["price"] == 1.0
    assert df.iloc[1]["avg_cost"] == 160.0


def test_combined_account_name_and_number():
    from core.importer import split_account
    assert split_account("Roth IRA ••••5678") == ("Roth IRA", "5678")
    assert split_account("Brokerage (4321)") == ("Brokerage", "4321")
    assert split_account("Brokerage-XXXX4321") == ("Brokerage", "4321")
    assert split_account("Z12344321") == (None, "4321")
    assert split_account("401k") == ("401k", None)
    df, _ = parse_holdings_csv("Account,Symbol,Quantity,Price\nRoth IRA ••••5678,VOO,2,650\n")
    assert df.iloc[0]["account"] == "Roth IRA" and df.iloc[0]["last_4"] == "5678"


def test_auto_import_watches_folder(tmp_path, monkeypatch):
    import os
    import time
    from core import autoimport, db as _db
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    _db.init_db()
    _db.replace_holdings(2, pd.DataFrame({"symbol": ["VXUS"], "shares": [5], "price": [60], "avg_cost": [None]}))
    assert autoimport.check() is None  # nothing to import yet
    f = tmp_path / "My_Holdings.csv"
    f.write_text("symbol,quantity,price,account,last_4\nVOO,2,600,Brokerage,\nCASH,100,1,Brokerage,\n")
    r = autoimport.check()
    assert r["ok"] and "Brokerage" in r["message"]
    h = _db.holdings_df()
    assert set(h.loc[h["account_id"] == 1, "symbol"]) == {"VOO"}
    assert set(h.loc[h["account_id"] == 2, "symbol"]) == {"VXUS"}  # accounts not in the file are untouched
    assert float(_db.accounts_df().set_index("id").loc[1, "cash"]) == 100
    assert autoimport.check() is None  # same file, not imported again
    f.write_text("symbol,quantity,price,account\nVTI,3,300,Brokerage\n")
    os.utime(f, (time.time() + 5, time.time() + 5))
    assert autoimport.check()["ok"]
    assert set(_db.holdings_df().query("account_id == 1")["symbol"]) == {"VTI"}
    # A file whose rows match no account leaves holdings alone and keeps the rows with no account.
    g = tmp_path / "other holdings.csv"
    g.write_text("symbol,quantity,account\nVOO,1,Nobody\n")
    os.utime(g, (time.time() + 10, time.time() + 10))
    r = autoimport.check()
    assert not r["ok"] and set(_db.holdings_df().query("account_id == 1")["symbol"]) == {"VTI"}
    p = _db.pending_df()
    assert list(p["symbol"]) == ["VOO"] and p.loc[0, "source"] == "Nobody" and "Settings > Accounts" in r["message"]
    _db.set_setting("auto_import", "0")
    assert autoimport.check() is None


def test_backup_and_restore(tmp_path, monkeypatch):
    from core import db as _db
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    _db.init_db()
    _db.set_setting("drift_threshold", "7")
    snap = _db.backup_bytes()
    _db.set_setting("drift_threshold", "9")
    kept = _db.restore_from_bytes(snap)
    assert _db.get_setting("drift_threshold") == "7"
    assert (tmp_path / "portfolio-before-restore.db").exists() is False and (tmp_path / kept).exists()
    import pytest
    with pytest.raises(ValueError):
        _db.restore_from_bytes(b"not a database")
    for damaged in (snap[:len(snap) // 2], snap[:8192] + b"U" * (len(snap) - 8192), snap[:-4096] + b"U" * 4096):
        with pytest.raises(ValueError, match="damaged"):
            _db.restore_from_bytes(damaged)
    assert _db.get_setting("drift_threshold") == "7"


def test_sector_fetch_retries_instead_of_saving_empty(tmp_path, monkeypatch):
    from core import sectors
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()

    class Empty:  # Yahoo answered with nothing (e.g. rate limited)
        info = {}

    class FundBroken:
        info = {"quoteType": "ETF"}

        @property
        def funds_data(self):
            raise RuntimeError("timeout")

    class YF:
        def __init__(self, t):
            self.t = t

        def Ticker(self, s):
            return self.t
    assert sectors._fetch_yahoo(YF(Empty()), "RDDT") is None
    assert sectors._fetch_yahoo(YF(FundBroken()), "VTI") is None
    h = pd.DataFrame({"symbol": ["AAA", "BBB", "CCC"], "group": ["US Stocks"] * 3})
    sectors.save_weights("AAA", {"Technology": 1.0})
    sectors.save_weights("BBB", {})
    assert sectors.symbols_needing_data(h) == ["CCC"]
    assert sectors.symbols_needing_data(h, include_empty=True) == ["BBB", "CCC"]


def test_cash_needed_in_band_buys_up_underweight_lines():
    # Underweight lines must reach target - threshold, not just overweight lines get diluted.
    cur = pd.Series({"VOO": 12.2, "VGT": 4.3, "VXUS": 2.9, "OLD": 80.6})
    n = cash_needed(cur, {"VOO": 50, "VGT": 30, "VXUS": 20}, threshold=10)
    total = 100 + n["in_band"]
    assert abs(n["in_band"] - 706) < 0.01  # OLD must fall to 10%: total 806
    assert 80.6 / total == pytest.approx(0.10)
    # bigger threshold, less cash
    assert cash_needed(cur, {"VOO": 50, "VGT": 30, "VXUS": 20}, threshold=20)["in_band"] < n["in_band"]
    # 0% target and a 0 threshold: impossible without selling
    assert cash_needed(cur, {"VOO": 50, "VGT": 30, "VXUS": 20}, threshold=0)["in_band"] is None
    # 60/40 vs 50/50 within 5 pts: A must fall to 55%
    m = cash_needed(pd.Series({"A": 60.0, "B": 40.0}), {"A": 50, "B": 50}, threshold=5)
    assert abs(m["in_band"] - (60 / 0.55 - 100)) < 0.01


def test_crypto_and_gold_funds_by_name():
    from core.classify import name_to_group, suggest_groups
    assert name_to_group("Calamos Bitcoin Structured Alt Protection ETF - January", "ETF") == "Crypto"
    assert name_to_group("Grayscale Ethereum Mini Trust ETF", "ETF") == "Crypto"
    assert name_to_group("abrdn Physical Silver Shares ETF", "ETF") == "Commodities"
    assert name_to_group("Goldman Sachs ActiveBeta U.S. Large Cap Equity ETF", "ETF") is None
    assert name_to_group("Bitcoin Depot Inc", "EQUITY") is None  # a stock stays a stock
    info = {"ZZBT": {"quoteType": "ETF", "category": "Derivative Income",
                     "longName": "Some Bitcoin Buffer ETF"}}
    row = suggest_groups(["ZZBT"], fetch=lambda s: info.get(s))[0]
    assert row["Suggested group"] == "Crypto" and "fund name" in row["Source"]


def test_crypto_coins_grouped_priced_and_in_sectors(tmp_path, monkeypatch):
    from core import prices, sectors
    from core.classify import suggest_groups
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    rows = {r["Ticker"]: r for r in suggest_groups(["SOL", "ADA", "SGB", "ONE"], use_internet=False)}
    assert all(r["Suggested group"] == "Crypto" for r in rows.values())
    assert rows["SOL"]["Name"] == "Solana" and rows["ONE"]["Name"] == "Harmony"
    db.replace_holdings(1, pd.DataFrame({"symbol": ["SOL", "BTC", "VTI"], "shares": [2, 0.01, 1],
                                         "price": [180, 95000, 300], "avg_cost": [None] * 3}))
    quotes = {"SOL-USD": 190.0, "SOL": 2.1, "BTC-USD": 100000.0, "BTC": 45.0, "VTI": 310.0}
    res = prices.refresh_prices(fetch=lambda s: quotes.get(s))
    got = dict(zip(db.holdings_df()["symbol"], db.holdings_df()["price"]))
    assert got == {"BTC": 100000.0, "SOL": 190.0, "VTI": 310.0} and res["failed"] == []
    # Ungrouped coins count as Crypto in Sectors and are never looked up there.
    h = db.holdings_df()
    assert sectors.symbols_needing_data(h) == ["VTI"]
    expo = sectors.exposure(h, {"VTI": {"Technology": 1.0}})
    assert set(expo.loc[expo["Symbol"].isin(["SOL", "BTC"]), "Sector"]) == {"Crypto"}


def test_coin_with_several_yahoo_ids_stops_at_first_hit(tmp_path, monkeypatch):
    from core import prices
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    db.replace_holdings(1, pd.DataFrame({"symbol": ["SGB"], "shares": [100], "price": [0.005], "avg_cost": [None]}))
    asked = []
    quotes = {"SGB1-USD": 0.006}
    res = prices.refresh_prices(fetch=lambda s: asked.append(s) or quotes.get(s))
    assert res["failed"] == [] and asked == ["SGB12186-USD", "SGB1-USD"]  # SGB-USD never tried
    asked.clear()
    prices.refresh_prices(fetch=lambda s: asked.append(s) or quotes.get(s))
    assert asked == ["SGB1-USD"]  # starts with the id that worked last time


def test_rows_with_no_account_are_held_then_moved(tmp_path, monkeypatch):
    from core import autoimport
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    db.replace_holdings(1, pd.DataFrame({"symbol": ["VTI"], "shares": [1], "price": [300], "avg_cost": [None]}))
    parsed, _ = parse_holdings_csv("symbol,shares,price,account\nVOO,2,600,\nCASH,50,1,\nQQQ,1,500,Brokerage 2\n")
    parsed["account_id"], _ = resolve_accounts(parsed, db.accounts_df(), None)
    autoimport.apply_import(parsed, replace=True)
    p = db.pending_df()
    assert sorted(p["symbol"]) == ["CASH", "QQQ", "VOO"]
    assert p.set_index("symbol").loc["QQQ", "source"] == "Brokerage 2"
    autoimport.apply_import(parsed, replace=True)  # importing again doesn't duplicate
    assert len(db.pending_df()) == 3
    ids = list(p.loc[p["symbol"].isin(["VOO", "CASH"]), "id"])
    db.apply_pending_plan({int(i): 1 for i in ids}, {}, {}, "Jan 1")
    h = db.holdings_df(1)
    assert set(h["symbol"]) == {"VTI", "VOO"}  # added; the account's other holdings stay
    assert float(db.accounts_df().set_index("id").loc[1, "cash"]) == 50
    assert list(db.pending_df()["symbol"]) == ["QQQ"]
    db.delete_pending(list(db.pending_df()["id"]))
    assert db.pending_df().empty


def test_goals_saved_separately_from_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    a = db.accounts_df()
    db.save_goals(pd.DataFrame({"id": [a.loc[0, "id"]], "goal_name": ["Trip"], "goal_amount": [5000.0], "goal_date": ["2027-06-01"]}))
    # editing the accounts table (no goal columns) keeps the goal
    db.save_accounts(a[["id", "name", "number", "tax_type", "excluded", "cash"]].assign(cash=10.0))
    r = db.accounts_df().set_index("id").loc[a.loc[0, "id"]]
    assert r["goal_amount"] == 5000 and r["goal_name"] == "Trip" and r["cash"] == 10
    # a new account added in the accounts table gets no goal
    db.save_accounts(pd.concat([a[["id", "name", "number", "tax_type", "excluded", "cash"]],
                                pd.DataFrame([{"name": "Crypto", "tax_type": "taxable"}])], ignore_index=True))
    assert db.accounts_df().set_index("name").loc["Crypto", "goal_amount"] is None or pd.isna(db.accounts_df().set_index("name").loc["Crypto", "goal_amount"])


@pytest.mark.parametrize("label", ["Cash & Cash Investments", "FCASH**", "CORE**", "Cash & Equivalents",
                                   "Uninvested cash", "$CASH", "USD", "Cash"])
def test_broker_cash_labels_become_cash(label):
    df, _ = parse_holdings_csv(f"Symbol,Quantity,Price,Market Value\nVOO,1,500,500\n{label},,,123.45\n")
    cash = df[df["symbol"] == "CASH"]
    assert len(cash) == 1 and cash["shares"].iloc[0] == pytest.approx(123.45)
    assert set(df["symbol"]) == {"VOO", "CASH"}


def test_core_ticker_without_stars_is_not_cash():
    df, _ = parse_holdings_csv("Symbol,Quantity,Price\nCORE,3,10\nSPAXX,50,1\n")
    assert set(df["symbol"]) == {"CORE", "SPAXX"}


def _empty_install(tmp_path, monkeypatch):
    from core import db as _db
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "data" / "p.db"))
    (tmp_path / "data").mkdir(exist_ok=True)
    _db.init_db()
    with _db.connect() as c:  # a real new install starts with no accounts
        c.execute("DELETE FROM accounts")
    return _db


def test_first_auto_import_creates_accounts(tmp_path, monkeypatch):
    from core import autoimport
    _db = _empty_install(tmp_path, monkeypatch)
    (tmp_path / "data" / "holdings.csv").write_text(
        "symbol,quantity,price,account,last_4\nVOO,2,600,Individual,2222\nCASH,50,1,Individual,2222\n"
        "VTI,1,300,Roth IRA,3333\nBTC,0.1,90000,Binance US,\nSGOV,5,100,,4444\n")
    r = autoimport.check()
    acc = _db.accounts_df().set_index("name")
    assert set(acc.index) == {"Individual", "Roth IRA", "Binance US", "Account 4444"}
    assert acc.loc["Roth IRA", "tax_type"] == "roth" and acc.loc["Individual", "tax_type"] == "taxable"
    assert acc.loc["Individual", "number"] == "2222" and float(acc.loc["Individual", "cash"]) == 50
    assert r["ok"] and "Created 4 accounts" in r["message"] and _db.pending_df().empty
    # Later imports never create accounts silently: a new account's rows wait in the holding area.
    import os, time
    f = tmp_path / "data" / "holdings2.csv"
    f.write_text("symbol,quantity,price,account\nVOO,1,600,Coinbase\n")
    os.utime(f, (time.time() + 5, time.time() + 5))
    autoimport.check()
    assert "Coinbase" not in set(_db.accounts_df()["name"]) and list(_db.pending_df()["source"]) == ["Coinbase"]


def test_new_accounts_from_held_rows(tmp_path, monkeypatch):
    from core import autoimport
    from core import db as _db
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    _db.init_db()  # example accounts: Brokerage, Roth IRA (5678), Savings (9012)
    assert autoimport.label_parts("Roth IRA (5678)") == ("Roth IRA", "5678")
    assert autoimport.label_parts("ending 4444") == (None, "4444")
    assert autoimport.label_parts("Coinbase") == ("Coinbase", None)
    keys = [autoimport.label_parts(x) for x in ["My Roth (1111)", "Coinbase", "ending 9012", "brokerage", None, "Coinbase"]]
    new = autoimport.new_accounts(keys)
    # existing name (Brokerage) and existing last 4 (9012) are left for the user to sort out; duplicates collapse
    assert list(new["name"]) == ["My Roth", "Coinbase"] and list(new["tax_type"]) == ["roth", "taxable"]
    assert autoimport.create_accounts(new) == ["My Roth", "Coinbase"]
    assert autoimport.create_accounts(new) == []  # names are taken now


def test_moved_app_folder_does_not_reimport(tmp_path, monkeypatch):
    from core import autoimport
    _db = _empty_install(tmp_path, monkeypatch)
    f = tmp_path / "data" / "holdings.csv"
    f.write_text("symbol,quantity,price,account\nVOO,2,600,Individual\n")
    assert autoimport.check()["ok"]
    assert _db.get_setting("auto_import_file") == "holdings.csv"  # just the name in the app's own data folder
    assert autoimport.check() is None
    # A record from before this change (full path, here an old location) counts as the same file.
    _db.set_setting("auto_import_file", str(tmp_path / "old place" / "data" / "holdings.csv"))
    assert autoimport.check() is None
    # A custom watch folder keeps the full path.
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "my holdings.csv").write_text("symbol,quantity,price,account\nVTI,1,300,Individual\n")
    _db.set_setting("watch_folder", str(other))
    assert autoimport.check()["ok"] and _db.get_setting("auto_import_file") == str(other / "my holdings.csv")


def test_first_import_same_name_two_accounts(tmp_path, monkeypatch):
    from core import autoimport
    _db = _empty_install(tmp_path, monkeypatch)
    (tmp_path / "data" / "holdings.csv").write_text(
        "symbol,quantity,price,account,last_4\nVOO,2,600,Individual,1111\nVTI,1,300,Individual,2222\n")
    r = autoimport.check()
    acc = _db.accounts_df().set_index("name")
    assert set(acc.index) == {"Individual 1111", "Individual 2222"}
    h = _db.holdings_df().merge(_db.accounts_df()[["id", "name"]], left_on="account_id", right_on="id")
    assert dict(zip(h["symbol"], h["name"])) == {"VOO": "Individual 1111", "VTI": "Individual 2222"}
    assert r["ok"] and _db.pending_df().empty


def test_renamed_new_account_still_gets_its_rows(tmp_path, monkeypatch):
    from core import autoimport
    from core.importer import parse_holdings_csv
    _db = _empty_install(tmp_path, monkeypatch)
    parsed, _ = parse_holdings_csv("symbol,quantity,price,account\nBTC,0.1,90000,Coinbase\n")
    parsed["account_id"] = None
    new = autoimport.new_accounts(zip(parsed["account"], parsed["last_4"]))
    new.loc[0, "name"] = "My Coinbase"  # edited in the import preview
    made = autoimport.create_accounts_by_key(new)
    parsed["account_id"] = autoimport.assign_new_accounts(parsed, made)
    assert autoimport.apply_import(parsed, replace=True) == 1
    assert _db.holdings_df()["account_id"].iloc[0] == int(_db.accounts_df().set_index("name").loc["My Coinbase", "id"])


def test_quit_stops_once(monkeypatch):
    import time
    from core import quit as quit_app
    calls = []
    monkeypatch.setattr(quit_app, "_exit", lambda: calls.append(1))
    monkeypatch.setattr(quit_app, "_started", False)
    assert quit_app.stop_soon(0.05) is True
    assert quit_app.stop_soon(0.05) is False  # a second click does nothing more
    time.sleep(0.3)
    assert calls == [1]


def _held(_db, csv):
    from core import autoimport
    from core.importer import parse_holdings_csv, resolve_accounts
    parsed, _ = parse_holdings_csv(csv)
    parsed["account_id"], _w = resolve_accounts(parsed, _db.accounts_df(), None, links=_db.links())
    autoimport.apply_import(parsed, replace=True)
    return parsed


def test_sorting_held_rows_creates_moves_and_remembers(tmp_path, monkeypatch):
    _db = _empty_install(tmp_path, monkeypatch)
    roth = _db.add_account("Roth IRA", None, "roth")
    _held(_db, "symbol,quantity,price,account,last_4\nVTI,10,300,Joint,5555\nBND,5,70,Joint,5555\n"
               "VXUS,4,60,IRA Old,\nVTI,2,300,IRA Old,\nCASH,100,1,IRA Old,\nJUNK,1,1,,\n")
    p = _db.pending_df()
    assert len(p) == 6
    ids = dict(zip(zip(p["symbol"], p["source"].fillna("")), p["id"]))
    plan = {int(ids[("VTI", "Joint (5555)")]): "new", int(ids[("BND", "Joint (5555)")]): "new",
            int(ids[("VXUS", "IRA Old")]): roth, int(ids[("VTI", "IRA Old")]): roth, int(ids[("CASH", "IRA Old")]): roth,
            int(ids[("JUNK", "")]): "delete"}
    res = _db.apply_pending_plan(plan, {"new": {"name": "Joint", "number": "5555", "tax_type": "taxable"}},
                                 {"Joint (5555)": "new", "IRA Old": roth}, "Dec 25")
    assert res == {"created": ["Joint"], "moved": 5, "deleted": 1}
    assert _db.pending_df().empty
    acc = _db.accounts_df().set_index("name")
    h = _db.holdings_df()
    assert set(h.loc[h["account_id"] == acc.loc["Joint", "id"], "symbol"]) == {"VTI", "BND"}
    assert float(acc.loc["Roth IRA", "cash"]) == 100
    assert set(_db.links_df()["label"]) == {"Joint (5555)", "IRA Old"}
    # Next import: both names go straight to their accounts, nothing waits
    _held(_db, "symbol,quantity,price,account,last_4\nVTI,11,300,Joint,5555\nVXUS,6,60,IRA Old,\n")
    assert _db.pending_df().empty
    h = _db.holdings_df()
    assert float(h.loc[(h["account_id"] == roth) & (h["symbol"] == "VXUS"), "shares"].iloc[0]) == 6


def test_two_linked_names_add_up_in_one_account(tmp_path, monkeypatch):
    _db = _empty_install(tmp_path, monkeypatch)
    roth = _db.add_account("Roth IRA", None, "roth")
    _held(_db, "symbol,quantity,price,account\nVTI,3,300,Old A\nVTI,4,300,Old B\n")
    p = _db.pending_df()
    _db.apply_pending_plan({int(i): roth for i in p["id"]}, {}, {"Old A": roth, "Old B": roth}, "Dec 25")
    assert float(_db.holdings_df().query("symbol == 'VTI'")["shares"].iloc[0]) == 7  # moved together: adds up
    _held(_db, "symbol,quantity,price,account\nVTI,5,300,Old A\nVTI,1,300,Old B\n")
    assert float(_db.holdings_df().query("symbol == 'VTI'")["shares"].iloc[0]) == 6  # re-import: adds up too


def test_link_forgotten_when_account_deleted(tmp_path, monkeypatch):
    _db = _empty_install(tmp_path, monkeypatch)
    a = _db.add_account("Temp")
    _db.apply_pending_plan({}, {}, {"Old": a}, "Dec 25")
    assert _db.links() == {"old": a}
    with _db.connect() as c:
        c.execute("DELETE FROM accounts WHERE id = ?", (a,))
    assert _db.links() == {} and _db.links_df().empty
    _held(_db, "symbol,quantity,price,account\nVTI,1,300,Old\n")
    assert len(_db.pending_df()) == 1


def test_name_only_row_joins_its_one_same_name_account(tmp_path, monkeypatch):
    from core import autoimport
    _empty_install(tmp_path, monkeypatch)
    new = autoimport.new_accounts([("Individual", "1111"), ("Individual", None)])
    assert list(new["name"]) == ["Individual"]
    made = autoimport.create_accounts_by_key(new)
    rows = pd.DataFrame({"account": ["Individual", "Individual"], "last_4": ["1111", None], "account_id": [None, None]})
    ids = autoimport.assign_new_accounts(rows, made)
    assert ids.iloc[0] == ids.iloc[1] is not None


def test_accounts_checked_flag(tmp_path, monkeypatch):
    from core import db as _db
    from conftest import _real_init_db
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "new.db"))
    _real_init_db()
    assert _db.get_setting("accounts_checked") == "0"  # new install: the step waits for the button
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "old.db"))
    _real_init_db()
    with _db.connect() as c:
        c.execute("DELETE FROM settings WHERE key = 'accounts_checked'")  # a 1.7.0 database with accounts
        c.execute("INSERT INTO accounts(name, tax_type) VALUES ('X', 'taxable')")
    _real_init_db()
    assert _db.get_setting("accounts_checked") == "1"


def test_pending_key_changes_when_row_is_replaced():
    from core import autoimport
    a = autoimport.pending_key({"id": 5, "source": "Joint (5555)", "symbol": "VTI", "shares": 10})
    b = autoimport.pending_key({"id": 5, "source": "IRA Old", "symbol": "BND", "shares": 3})  # same id, reused
    assert a != b


def test_cash_rows_not_combined_by_shares():
    from core import db as _db
    df = pd.DataFrame({"symbol": ["CASH", "CASH", "VTI", "VTI"], "shares": [50, 1, 2, 3],
                       "price": [1, 200, 300, 300], "avg_cost": [None, None, 100, 200]})
    out = _db.combine_rows(df)
    assert _db.cash_total(out) == _db.cash_total(df)
    vti = out[out["symbol"] == "VTI"].iloc[0]
    assert vti["shares"] == 5 and abs(vti["avg_cost"] - 160) < 1e-9


def test_sorting_adds_to_or_replaces_shares_already_there(tmp_path, monkeypatch):
    _db = _empty_install(tmp_path, monkeypatch)
    roth = _db.add_account("Roth IRA", None, "roth")
    _db.upsert_holdings(roth, pd.DataFrame({"symbol": ["VTI"], "shares": [10], "price": [300], "avg_cost": [None]}))
    for add, want in ((True, 15), (False, 5)):
        _db.save_pending(pd.DataFrame({"symbol": ["VTI"], "shares": [5], "price": [300], "avg_cost": [None], "source": ["Old"]}))
        p = _db.pending_df()
        assert _db.pending_overlap({int(p["id"].iloc[0]): roth}) == {roth: ["VTI"]}
        _db.apply_pending_plan({int(p["id"].iloc[0]): roth}, {}, {}, "Dec 25", add_to_existing=add)
        assert float(_db.holdings_df().query("symbol == 'VTI'")["shares"].iloc[0]) == want
        _db.upsert_holdings(roth, pd.DataFrame({"symbol": ["VTI"], "shares": [10], "price": [300], "avg_cost": [None]}))


def test_same_name_other_last4_is_another_account(tmp_path, monkeypatch):
    from core import autoimport
    from core.importer import parse_holdings_csv, resolve_accounts
    _db = _empty_install(tmp_path, monkeypatch)
    ind = _db.add_account("Individual", "1111")
    parsed, _ = parse_holdings_csv("symbol,quantity,price,account,last_4\nVTI,1,300,Individual,1111\nVOO,1,500,Individual,2222\nBND,1,70,Individual,\n")
    ids, _w = resolve_accounts(parsed, _db.accounts_df(), None)
    assert list(ids) == [ind, None, ind]
    new = autoimport.new_accounts(zip(parsed["account"], parsed["last_4"]))
    assert list(new["name"]) == ["Individual 2222"]


def test_new_account_problems():
    from core import autoimport
    assert autoimport.new_account_problems({"a": {"name": "Joint"}}, ["Roth IRA"]) == []
    assert autoimport.new_account_problems({"a": {"name": "  "}}, [])
    assert autoimport.new_account_problems({"a": {"name": "Joint"}, "b": {"name": "joint"}}, [])
    assert autoimport.new_account_problems({"a": {"name": "Roth IRA"}}, ["Roth IRA"])
    assert autoimport.new_account_problems({"a": {"name": "Delete"}}, [])


def test_settings_accounts_opens_during_check_step(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from core import db as _db
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "a.db"))
    _db.init_db()
    _db.set_setting("use_internet", "0")
    _db.set_setting("accounts_checked", "0")
    app = Path(__file__).resolve().parent.parent / "app" / "main.py"
    at = AppTest.from_file(str(app), default_timeout=60)
    at.session_state["settings_open"] = True
    at.session_state["settings_section"] = "Accounts"
    at.run()
    assert not at.exception
    assert any(b.label == "Accounts look right" for b in at.button)


def _sort_all(_db, aid):
    p = _db.pending_df()
    _db.apply_pending_plan({int(i): aid for i in p["id"]}, {}, {}, "Dec 25")  # defaults: add only if fresh


def test_resorting_a_reimported_file_replaces_not_doubles(tmp_path, monkeypatch):
    _db = _empty_install(tmp_path, monkeypatch)
    ind = _db.add_account("Individual")
    csv = "symbol,quantity,price,account\nVOO,10,500,Somewhere\nCASH,100,1,Somewhere\n"
    _held(_db, csv)
    _sort_all(_db, ind)
    _held(_db, csv)  # next day's file, same holdings
    _sort_all(_db, ind)
    assert float(_db.holdings_df().query("symbol == 'VOO'")["shares"].iloc[0]) == 10
    assert float(_db.accounts_df().set_index("name").loc["Individual", "cash"]) == 100


def test_matched_row_plus_waiting_row_from_one_import_add_up(tmp_path, monkeypatch):
    _db = _empty_install(tmp_path, monkeypatch)
    ind = _db.add_account("Individual")
    _held(_db, "symbol,quantity,price,account\nVOO,10,500,Individual\nVOO,5,500,Elsewhere\n")
    _sort_all(_db, ind)
    assert float(_db.holdings_df().query("symbol == 'VOO'")["shares"].iloc[0]) == 15


def test_two_waiting_names_sorted_separately_add_up(tmp_path, monkeypatch):
    _db = _empty_install(tmp_path, monkeypatch)
    ind = _db.add_account("Individual")
    _held(_db, "symbol,quantity,price,account\nVOO,3,500,Old A\nVOO,4,500,Old B\n")
    p = _db.pending_df()
    a = p.loc[p["source"] == "Old A", "id"].iloc[0]
    _db.apply_pending_plan({int(a): ind}, {}, {}, "Dec 25")
    _sort_all(_db, ind)
    assert float(_db.holdings_df().query("symbol == 'VOO'")["shares"].iloc[0]) == 7


def test_getting_started_steps_clickable(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from core import db as _db
    from core.importer import parse_holdings_csv, resolve_accounts
    from core import autoimport
    from conftest import _real_init_db
    monkeypatch.setattr(_db, "init_db", _real_init_db)  # a real new install: no example accounts
    app = str(Path(__file__).resolve().parent.parent / "app" / "main.py")
    for imported in (False, True):
        (tmp_path / str(imported)).mkdir()
        _empty_install(tmp_path / str(imported), monkeypatch)
        _db.set_setting("use_internet", "0")
        if imported:
            parsed, _ = parse_holdings_csv("symbol,quantity,price,account,last_4\nVTI,1,300,Individual,1111\n")
            autoimport.accounts_from_file(parsed)
            parsed["account_id"], _w = resolve_accounts(parsed, _db.accounts_df(), None)
            autoimport.apply_import(parsed)
        at = AppTest.from_file(app, default_timeout=60)
        at.run()
        assert not at.exception
        assert any(m.value.startswith("**Next:**") for m in at.markdown)
        for key in ("import", "check", "groups", "targets"):
            at.button(key=f"gs_step_{key}").click().run()
            assert not at.exception
            words = [m.value.split(":**")[0] for m in at.markdown if m.value.startswith("**")]
            assert any(w in ("**Next", "**Done", "**Later") for w in words)
            assert "0 ungrouped" not in " ".join(m.value for m in at.markdown)
        assert any(b.label == "Accounts look right" for b in at.button) is False  # viewing Set targets
        at.button(key="gs_step_check").click().run()
        assert any(b.label == "Accounts look right" for b in at.button) == imported


def test_account_summary_totals_every_account():
    from core import summary
    accts = pd.DataFrame([dict(id=1, name="A", excluded=0, cash=100.0), dict(id=2, name="B", excluded=1, cash=0.0),
                          dict(id=3, name="C", excluded=0, cash=float("nan"))])
    hold = pd.DataFrame([dict(account_id=1, symbol="VTI", value=900.0), dict(account_id=2, symbol="BTC", value=1000.0),
                         dict(account_id=3, symbol="X", value=float("nan"))])
    s = summary.account_summary(accts, hold)
    assert s["total"] == 2000 and s["cash"] == 100 and s["invested"] == 1900
    assert [r["name"] for r in s["rows"]] == ["A", "B", "C"]          # high to low value, ties by name, excluded mixed in
    assert [round(r["pct"]) for r in s["rows"]] == [50, 50, 0]
    assert s["rows"][0]["symbols"] == ["VTI"]
    empty = summary.account_summary(accts.iloc[0:0], hold.iloc[0:0])
    assert empty["total"] == 0 and empty["rows"] == []
    zero = summary.account_summary(accts.assign(cash=0.0), hold.iloc[0:0])
    assert all(r["pct"] == 0 for r in zero["rows"])


def test_out_of_band_accounts():
    from core import summary
    cur = pd.Series({"Stocks": 80.0, "Bonds": 20.0})
    items = [("Drifted", cur, {"Stocks": 60, "Bonds": 40}), ("OK", cur, {"Stocks": 79, "Bonds": 21}),
             ("No targets", cur, {}), ("Empty", pd.Series(dtype=float), {"Stocks": 100})]
    assert summary.out_of_band_accounts(items, 5) == ["Drifted"]


def test_overview_tab_renders(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from core import db as _db
    from conftest import _real_init_db
    monkeypatch.setattr(_db, "init_db", _real_init_db)
    app = str(Path(__file__).resolve().parent.parent / "app" / "main.py")
    for with_accounts in (False, True):
        d = tmp_path / str(with_accounts)
        d.mkdir()
        _empty_install(d, monkeypatch)
        _db.set_setting("use_internet", "0")
        if with_accounts:
            a = _db.add_account("Individual", "1111", "taxable")
            _db.replace_holdings(a, pd.DataFrame([dict(symbol="VTI", shares=10, price=300.0, avg_cost=None)]))
        at = AppTest.from_file(app, default_timeout=60)
        at.run()
        assert not at.exception
        assert [t.label.split(": ")[-1] for t in at.tabs][:2] == ["Overview", "Sectors"]
        if with_accounts:
            assert any(m.label == "Total value" and m.value == "$3,000.00" for m in at.metric)
        else:
            assert any("No accounts yet" in i.value for i in at.info)


def test_goal_state_dates():
    from core import summary
    from core.rebalance import goal_progress
    today = pd.Timestamp("2026-12-26")
    st_ = lambda v, d: summary.goal_state(goal_progress(v, 1000, d, today=today), d, today=today)
    assert st_(500, "2026-12-31") == "due_this_month"    # later this month: not passed
    assert st_(500, "2026-12-01") == "passed"
    assert st_(500, "2025-06-30") == "passed"
    assert st_(500, "2027-06-30") == "monthly"
    assert st_(500, None) == "no_date"
    assert st_(500, float("nan")) == "no_date"          # an empty date arrives from the db as NaN
    assert goal_progress(500, 1000, float("nan"), today=today)["months_left"] is None
    assert st_(1000, "2026-12-01") == "reached"


def test_overview_goal_without_date_shows_no_nan(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from core import db as _db
    from conftest import _real_init_db
    monkeypatch.setattr(_db, "init_db", _real_init_db)
    _empty_install(tmp_path, monkeypatch)
    _db.set_setting("use_internet", "0")
    a = _db.add_account("Saver", "1111", "taxable")
    b = _db.add_account("Dated", "2222", "taxable")
    _db.replace_holdings(a, pd.DataFrame([dict(symbol="SGOV", shares=5, price=70.0, avg_cost=None)]))
    _db.replace_holdings(b, pd.DataFrame([dict(symbol="SGOV", shares=5, price=70.0, avg_cost=None)]))
    _db.save_goals(pd.DataFrame([dict(id=a, goal_name="No date", goal_amount=1000.0, goal_date=None),
                                 dict(id=b, goal_name="Dated", goal_amount=1000.0, goal_date="2030-06-30")]))
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app" / "main.py"), default_timeout=60)
    at.run()
    assert not at.exception
    caps = [c.value for c in at.caption]
    assert not any("nan" in c for c in caps)
    assert any("Add a goal date" in c for c in caps)
    assert any("/month" in c for c in caps)


def test_value_history_series_and_changes():
    from core import summary
    hist = pd.DataFrame([dict(day="2026-10-01", account_id=1, invested=100.0, cash=0.0),
                         dict(day="2026-10-01", account_id=2, invested=50.0, cash=10.0),
                         dict(day="2026-12-20", account_id=1, invested=120.0, cash=float("nan")),
                         dict(day="2026-12-26", account_id=1, invested=130.0, cash=5.0)])
    today = pd.Timestamp("2026-12-26")
    s = summary.total_series(hist, "All", today=today)
    assert list(s["total"]) == [160.0, 120.0, 135.0]
    assert list(summary.total_series(hist, "1M", today=today)["total"]) == [120.0, 135.0]
    assert summary.total_series(hist.iloc[0:0]).empty
    rows = [dict(id=1, name="A", invested=130.0, cash=5.0)]
    assert not summary.history_changed(hist[hist["day"] == "2026-12-26"], rows)
    assert summary.history_changed(hist[hist["day"] == "2026-12-26"], [dict(id=1, name="A", invested=131.0, cash=5.0)])
    assert summary.history_changed(hist.iloc[0:0], rows)


def test_overview_saves_one_snapshot_per_day(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from core import db as _db
    from conftest import _real_init_db, latest_day
    monkeypatch.setattr(_db, "init_db", _real_init_db)
    _empty_install(tmp_path, monkeypatch)
    _db.set_setting("use_internet", "0")
    a = _db.add_account("Individual", "1111", "taxable")
    _db.replace_holdings(a, pd.DataFrame([dict(symbol="VTI", shares=10, price=300.0, avg_cost=None)]))
    app = str(Path(__file__).resolve().parent.parent / "app" / "main.py")
    at = AppTest.from_file(app, default_timeout=60)
    at.run()
    assert not at.exception
    h = _db.history_df()
    assert len(h) == 1 and h.iloc[0]["invested"] == 3000.0
    assert any("fills in as you use the app" in c.value for c in at.caption)
    _db.update_prices({"VTI": 310.0})          # a price change later the same day replaces the day's values
    AppTest.from_file(app, default_timeout=60).run()
    h = _db.history_df()
    assert len(h) == 1 and h.iloc[0]["invested"] == 3100.0
    _db.save_history_day("2026-01-02", [dict(id=a, name="Individual", invested=2000.0, cash=0.0)])
    at = AppTest.from_file(app, default_timeout=60)
    at.run()
    assert not at.exception
    assert latest_day(at)["since_label"].startswith("Since Jan 2")
    b = _db.add_account("Roth", "2222", "roth")
    _db.replace_holdings(b, pd.DataFrame([dict(symbol="VXUS", shares=10, price=60.0, avg_cost=None)]))
    at = AppTest.from_file(app, default_timeout=60)
    at.run()
    at.selectbox(key="acct_pick").select("Individual").run()
    assert not at.exception
    assert latest_day(at)["since"] == "+$1,100.00 (+55.0%)"   # 2000 -> 3100, Roth left out
    at.selectbox(key="acct_pick").select("Roth").run()
    assert any("Not enough days saved for Roth" in c.value for c in at.caption)


def test_new_target_row_waits_until_its_complete():
    from core import summary
    known = ["VOO", "BND"]
    check = lambda t, p: summary.new_target_problem(pd.Series(t), pd.Series(p, dtype=float), known)
    assert check(["VOO", "BND"], [60, 40]) is None
    assert check(["VOO", "BND"], [100, None]) is None                # clearing a listed ticker is fine
    assert check(["VOO", "BND", None], [60, 40, None]) == "give the new row a ticker."
    assert check(["VOO", "BND", "gld"], [60, 40, None]) == "give GLD a target."
    assert check(["VOO", "BND", "GLD"], [50, 40, 10]) is None
    assert check(["VOO", "BND", " voo "], [60, 40, None]).startswith("VOO is in the table twice")
    assert summary.new_target_problem(pd.Series(["BRK.B", "brk-b"]), pd.Series([0.0, 100.0]), ["BRK.B"]).startswith("BRK-B is already in the table as BRK.B")


def test_change_text_and_one_week_range():
    from core import summary
    assert summary.change_text(110, 100) == "+$10.00 (+10.0%)"
    assert summary.change_text(1500, 2000) == "−$500.00 (−25.0%)"
    assert summary.change_text(100, 100) == "$0.00 (0.0%)"
    assert summary.change_text(100020, 100000) == "+$20.00 (+0.02%)"
    assert summary.change_text(100005, 100000) == "+$5.00 (<0.01%)"
    assert summary.change_text(50, 0) == "+$50.00"  # nothing to take a percentage of
    hist = pd.DataFrame({"day": ["2026-12-19", "2026-12-20", "2026-12-27"], "account_id": 1, "name": "A",
                         "invested": [1.0, 2.0, 3.0], "cash": 0.0})
    assert list(summary.total_series(hist, "1W", today=pd.Timestamp("2026-12-27"))["total"]) == [2.0, 3.0]


def test_hover_lines_name_the_last_saved_day_after_a_gap():
    from core import summary
    s = pd.DataFrame({"day": pd.to_datetime(["2026-12-20", "2026-12-21", "2026-12-28", "2027-01-04"]),
                      "total": [100.0, 110.0, 99.0, 99.0]})
    out = summary.hover_lines(s)
    assert list(out["label"]) == ["", "From previous day", "From Dec 21", "From Dec 28, 2026"]
    assert list(out["prev"]) == ["", "+$10.00 (+10.0%)", "−$11.00 (−10.0%)", "$0.00 (0.0%)"]
    assert list(out["since"])[2] == "−$1.00 (−1.0%)"
    assert list(out["since_label"]) == [""] + ["Since Dec 20, 2026"] * 3
    assert list(out["date"])[::3] == ["Dec 20, 2026", "Jan 4, 2027"] and list(out["value"])[1] == "$110.00"


def test_renaming_a_group_keeps_its_tickers_and_targets(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    db.save_symbol_groups(pd.DataFrame([dict(symbol="BND", group="Bonds"), dict(symbol="VTI", group="US Stocks")]))
    db.save_targets("acct:1", {"US Stocks": 60, "Bonds": 40})
    g = db.groups_df()
    g = g.assign(old_name=g["name"])
    swap = {"Bonds": "US Stocks", "US Stocks": "Bonds", "Cash Equivalents": "Cash Funds"}  # two names swapped, one new
    db.save_groups(g.assign(name=g["name"].replace(swap)))
    assert db.get_targets("acct:1") == {"Bonds": 60, "US Stocks": 40}
    sg = db.symbol_groups_df().set_index("symbol")["group"]
    assert sg["BND"] == "US Stocks" and sg["VTI"] == "Bonds" and sg["SGOV"] == "Cash Funds"
    # a deleted row deletes the group, a new row (no old name) adds one, even with the deleted one's name
    g = db.groups_df()
    g = g.assign(old_name=g["name"])
    g = pd.concat([g[g["name"] != "Bonds"], pd.DataFrame([dict(name="Bonds", old_name=None)])], ignore_index=True)
    db.save_groups(g)
    assert "Bonds" in set(db.groups_df()["name"]) and db.get_targets("acct:1") == {"US Stocks": 40}


def test_ticker_groups_can_be_removed(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    sg = db.symbol_groups_df()
    db.save_symbol_groups(sg[sg["symbol"] != "SGOV"], removed={"SGOV"})
    assert "SGOV" not in set(db.symbol_groups_df()["symbol"])


def test_new_account_never_inherits_a_deleted_ones_targets(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    b = db.add_account("B")
    db.save_targets(db.account_scope(b), {"Bonds": 100})
    db.save_ticker_targets(db.account_scope(b), {"BND": 100})
    db.save_targets(db.COMBINED_SCOPE, {"Bonds": 100})
    acc = db.accounts_df()
    db.save_accounts(acc[acc["name"] != "B"])
    c = db.add_account("C")
    assert c > b and db.get_targets(db.account_scope(b)) == {} and db.get_ticker_targets(db.account_scope(b)) == {}
    assert db.get_targets(db.COMBINED_SCOPE) == {"Bonds": 100}
    db.save_accounts(db.accounts_df().iloc[0:0])  # deleting every account works too
    assert db.accounts_df().empty
    assert db.add_account("D") > c


def test_older_database_keeps_everything_and_skips_used_ids(tmp_path, monkeypatch):
    """A database from before 1.11.0: no id record, targets left over from a deleted account, and its history."""
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    db.save_targets("acct:1", {"Bonds": 100})
    with db.connect() as c:
        c.execute("INSERT INTO ticker_targets VALUES ('acct:8', 'BND', 100)")
        c.execute("INSERT INTO value_history VALUES ('2026-01-02', 9, 'Gone', 5, 5)")
        c.execute("DELETE FROM settings WHERE key = 'last_account_id'")
    before = db.accounts_df()
    db.init_db()
    pd.testing.assert_frame_equal(db.accounts_df(), before)
    assert db.get_targets("acct:1") == {"Bonds": 100} and db.get_ticker_targets("acct:8") == {}
    assert len(db.history_df()) == 1
    assert db.add_account("New") == 10


def test_import_without_prices_or_costs_keeps_the_saved_ones(tmp_path, monkeypatch):
    from core import autoimport
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    db.replace_holdings(1, pd.DataFrame([dict(symbol="VTI", shares=10, price=100, avg_cost=50),
                                         dict(symbol="BND", shares=5, price=70, avg_cost=None)]))
    db.replace_holdings(2, pd.DataFrame([dict(symbol="GLD", shares=1, price=200, avg_cost=150)]))
    for replace in (True, False):
        rows, _ = parse_holdings_csv("account,symbol,shares\nBrokerage,VTI,12\nBrokerage,GLD,1\nBrokerage,NEW,3\n")
        rows["account_id"] = 1
        autoimport.apply_import(rows, replace=replace)
        h = db.holdings_df(1).set_index("symbol")
        assert h.loc["VTI", ["shares", "price", "avg_cost"]].tolist() == [12, 100, 50]
        assert h.loc["GLD", "price"] == 200 and pd.isna(h.loc["GLD", "avg_cost"])  # a price is the same everywhere, a cost isn't
        assert h.loc["NEW", "price"] == 0
    assert "BND" not in h.index
    db.replace_holdings(1, pd.DataFrame([dict(symbol="VTI", shares=12, price=100, avg_cost=None)]))  # Holdings tab: cleared stays cleared
    assert pd.isna(db.holdings_df(1).iloc[0]["avg_cost"])


def test_small_trades_are_folded_so_buys_are_paid_for():
    from core.rebalance import fit_min_trade
    cur = pd.Series(dict(a=220.0, b=220.0, c=220.0, d=220.0, e=120.0))
    ch, _ = plan_group_trades(cur, {k: 20 for k in cur.index})
    fit = fit_min_trade(ch, cur, 25)
    assert sum(fit.values()) == pytest.approx(0) and fit["e"] == pytest.approx(80)
    assert all(abs(v) >= 24.99 for v in fit.values())
    # $100 over five equal lines: four buys of $25 instead of none
    even = pd.Series({k: 1000.0 for k in "abcde"})
    ch, _ = plan_group_trades(even, {k: 20 for k in "abcde"}, cash_in=100)
    fit = fit_min_trade(ch, even, 25)
    assert sorted(fit.values()) == pytest.approx([25] * 4)
    assert fit_min_trade({"a": 10.0}, even, 25) == {}                        # too little for one trade
    assert fit_min_trade({"a": 500.0, "b": -500.0}, even, 25) == {"a": 500.0, "b": -500.0}


def test_folded_trades_hold_for_many_cases():
    import random
    from core.rebalance import fit_min_trade
    rnd = random.Random(4)
    for _ in range(3000):
        n = rnd.randint(1, 9)
        names = [f"T{i}" for i in range(n)]
        cur = pd.Series({k: rnd.choice([0.0, 5.0, rnd.uniform(1, 80), rnd.uniform(50, 5000)]) for k in names})
        w = [rnd.choice([0, rnd.random()]) for _ in names]
        w[0] += 0.01
        tg = {k: 100 * x / sum(w) for k, x in zip(names, w)}
        cash, least = rnd.choice([0, 0, rnd.uniform(1, 300)]), rnd.choice([0, 25, 100])
        ch, _ = plan_group_trades(cur, tg, cash_in=cash, threshold=rnd.choice([0, 5]))
        fit = fit_min_trade(ch, cur, least)
        assert all(abs(v) >= least - 0.01 for v in fit.values())
        assert all(-v <= cur.get(g, 0) + 0.01 for g, v in fit.items() if v < 0)       # never sells more than is held
        assert sum(fit.values()) <= cash + 0.02                                       # buys are paid for
        assert all(ch[g] * v > 0 for g, v in fit.items())                             # a buy never turns into a sell
        for g, v in fit.items():                                                      # and none grows out of proportion
            assert abs(v) <= abs(ch[g]) + least * n + 0.02


def test_wash_sales_between_accounts():
    from core.classify import is_coin
    from core.rebalance import wash_sales
    h = holdings([("VTI", "US Stocks", 10, 100, 120), ("BTC", "Crypto", 1, 1000, 2000)])
    sell = symbol_trades({"US Stocks": -500, "Crypto": -500}, h, account="Individual", tax_type="taxable", preferred={})
    buy = symbol_trades({"US Stocks": 300, "Crypto": 300}, h, account="Roth", tax_type="roth", preferred={})
    got = wash_sales([("Individual", "taxable", sell), ("Roth", "roth", buy)], exempt=is_coin)
    assert got == [dict(symbol="VTI", loss=100.0, seller="Individual", buyer="Roth", roth=True)]
    assert wash_sales([("Other", "taxable", buy), ("Individual", "taxable", sell)], exempt=is_coin)[0]["roth"] is False
    assert wash_sales([("Roth", "roth", sell), ("Individual", "taxable", buy)]) == []       # losses in a Roth don't count
    gain = symbol_trades({"US Stocks": -500}, holdings([("VTI", "US Stocks", 10, 100, 50)]), account="I", tax_type="taxable", preferred={})
    assert wash_sales([("I", "taxable", gain), ("Roth", "roth", buy)]) == []


def test_automatic_backups(tmp_path, monkeypatch):
    from datetime import date
    from core import snapshots
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "data" / "p.db"))
    db.init_db()
    folder = tmp_path / "backups"
    assert snapshots.default_folder() == str(folder)
    assert snapshots.run(date(2026, 1, 1))["ok"] and snapshots.run(date(2026, 1, 1)) is None
    (folder / "portfolio-before-1.0.0.db").write_text("mine")
    (folder / "portfolio-auto-notes.db").write_text("mine")
    db.set_setting("backup_keep", "3")
    for d in range(2, 7):
        assert snapshots.run(date(2026, 1, d))["ok"]
    assert [str(d) for d, _ in snapshots.saved(str(folder))] == ["2026-01-06", "2026-01-05", "2026-01-04"]
    assert (folder / "portfolio-before-1.0.0.db").exists() and (folder / "portfolio-auto-notes.db").exists()
    assert not list(folder.glob("*.tmp"))
    db.set_setting("backup_every", "Every week")
    assert snapshots.run(date(2026, 1, 12)) is None and snapshots.run(date(2026, 1, 13))["ok"]
    db.set_setting("drift_threshold", "9")
    db.restore_from_bytes(snapshots.saved(str(folder))[1][1].read_bytes())  # an automatic backup restores
    assert db.get_setting("drift_threshold") == "5.0"
    db.set_setting("backup_folder", str(tmp_path / "typo" / "folder"))
    assert snapshots.run(date(2026, 3, 1))["ok"] is False and not (tmp_path / "typo").exists()
    db.set_setting("auto_backup", "0")
    assert snapshots.run(date(2026, 4, 1)) is None


def test_every_restore_keeps_its_own_copy(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    snap = db.backup_bytes()
    kept = [db.restore_from_bytes(snap) for _ in range(3)]
    assert len(set(kept)) == 3 and len(list(tmp_path.glob("portfolio-before-restore-*.db"))) == 3
    for _ in range(4):
        db.restore_from_bytes(snap)
    assert len(list(tmp_path.glob("portfolio-before-restore-*.db"))) == 5


def test_rebalance_holds_trades_back_without_a_price_and_warns_of_a_wash_sale(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from conftest import _real_init_db
    monkeypatch.setattr(db, "init_db", _real_init_db)
    _empty_install(tmp_path, monkeypatch)
    db.set_setting("use_internet", "0")
    a, b = db.add_account("Individual"), db.add_account("My Roth", None, "roth")
    for i, vti, bnd in ((a, 90, 10), (b, 10, 90)):
        db.replace_holdings(i, pd.DataFrame([dict(symbol="VTI", shares=vti, price=100, avg_cost=120),
                                             dict(symbol="BND", shares=bnd, price=100, avg_cost=90)]))
        db.set_target_by(i, "ticker")
        db.save_ticker_targets(db.account_scope(i), {"VTI": 50, "BND": 50})
    app = str(Path(__file__).resolve().parent.parent / "app" / "main.py")
    at = AppTest.from_file(app, default_timeout=60).run()
    assert not at.exception
    assert sum("Possible wash sale" in e.value and "gone for good" in e.value for e in at.error) == 2
    assert not any("No price for" in w.value for w in at.warning)
    db.update_prices({"BND": 0})
    at = AppTest.from_file(app, default_timeout=60).run()
    assert not at.exception and not at.error
    assert sum("Trades are held back" in w.value for w in at.warning) == 2
    assert any("totals here are too low" in w.value for w in at.warning)


def test_a_split_sale_stays_at_or_above_the_minimum():
    import random
    from core.rebalance import _split_sale
    assert _split_sale([100, 500], 110, 25) == [85, 25]         # not 100 and 10
    assert _split_sale([30, 500], 40, 25) == [0, 40]            # can't be split: all from the one that can cover it
    assert _split_sale([10, 500], 40, 25) == [0, 40]            # a small holding is left alone
    assert _split_sale([10, 30], 40, 25) == [10, 30]            # selling out of the group sells everything
    rnd = random.Random(7)
    under = 0
    for _ in range(5000):
        values = [rnd.choice([rnd.uniform(1, 60), rnd.uniform(20, 900)]) for _ in range(rnd.randint(1, 6))]
        amount = rnd.uniform(25, sum(values)) if sum(values) > 25 else sum(values)
        out = _split_sale(values, amount, 25)
        assert sum(out) == pytest.approx(amount) and all(-0.001 <= x <= v + 0.01 for x, v in zip(out, values))
        small = [x for x in out if 0.005 < x < 24.99]
        under += bool(small) and sum(v for v in values if v >= 25) >= amount
    assert under < 50                                            # only when no split could avoid it
    h = holdings([("A", "US Stocks", 1, 100, None), ("B", "US Stocks", 5, 99, None)])
    tr = symbol_trades({"US Stocks": -505}, h, account="x", tax_type="roth", preferred={}, min_trade=25)
    assert sorted(tr["Amount ($)"]) == [-480, -25]


def test_total_return():
    from core.summary import account_return, sort_holdings, total_return
    h = pd.DataFrame([dict(shares=10, price=110, avg_cost=100), dict(shares=10, price=90, avg_cost=100),
                      dict(shares=1, price=5, avg_cost=5), dict(shares=2, price=50, avg_cost=0),
                      dict(shares=1, price=0, avg_cost=5), dict(shares=1, price=5, avg_cost=None)])
    h["symbol"] = list("ABCDEF")
    a = account_return(h)
    assert (a["text"], a["left_out"], a["dividends"]) == ("+$100.00 (+5.0%)", ["E", "F"], 0) and account_return(h.iloc[4:])["text"] == ""
    a = account_return(h, {"A": 20, "E": 5})
    assert (a["text"], a["dividends"]) == ("+$120.00 (+6.0%)", 20)
    assert list(total_return(h, {"A": 20}).iloc[0]) == [120, 0.12, "+$120.00", "+12.0%", 0]
    r = total_return(h)
    assert list(r["gain_text"]) == ["+$100.00", "−$100.00", "$0.00", "+$100.00", "", ""]
    assert list(r["pct_text"]) == ["+10.0%", "−10.0%", "0.0%", "", "", ""]
    h = h.assign(value=h["shares"] * h["price"]).join(r)
    order = lambda *a: "".join(sort_holdings(h, *a)["symbol"])  # noqa: E731
    assert order() == "ABDCFE" and order("Symbol", False) == "ABCDEF"
    assert order("Total return") == "ADCBFE" and order("Total return", False) == "BCADFE"  # blanks last both ways
    assert order("Return %") == "ACBDFE" and order("Return %", False) == "BCADFE"
    assert list(sort_holdings(h.iloc[:0])["symbol"]) == []
    h["name"] = ["beta", "Alpha", "", "Gamma", "", "delta"]
    assert order("Name", False) == "BAFDCE" and order("Name") == "DFABCE"


def test_profiles_are_separate(tmp_path, monkeypatch):
    from datetime import date
    from core import autoimport, profiles, snapshots
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "data" / "portfolio.db"))
    db.init_db()
    assert profiles.every() == {"main": "Me"} and not (tmp_path / "data" / "profiles.json").exists()
    db.set_setting("drift_threshold", "7")
    db.save_ticker_targets(db.COMBINED_SCOPE, {"VTI": 100})
    mom = profiles.create("Mom", copy_from="main")
    dad = profiles.create("D\u00e1d & co")
    assert (mom, dad) == ("2-mom", "3-dad-co")
    assert profiles.name_problem("mom") and profiles.name_problem(" ") and not profiles.name_problem("Mom", mom)
    with pytest.raises(ValueError):
        profiles.create("MOM")

    here = {"pid": mom}
    monkeypatch.setattr(profiles, "current", lambda: here["pid"])
    monkeypatch.setattr(db, "_profile_path", profiles.path)
    assert db.get_setting("drift_threshold") == "7" and db.get_ticker_targets(db.COMBINED_SCOPE) == {"VTI": 100}
    db.set_setting("min_trade", "99")
    db.set_setting("theme", "dark")
    first = int(db.accounts_df()["id"].iloc[0])
    db.replace_holdings(first, pd.DataFrame([dict(symbol="VTI", shares=1, price=1, avg_cost=1)]))
    assert snapshots.run(date(2026, 1, 1))["message"] == "Saved portfolio-2-mom-auto-2026-01-01.db."
    # the first profile sees none of that, except how the app looks
    here["pid"] = "main"
    assert db.get_setting("min_trade") == "25" and db.get_setting("theme") == "dark" and db.holdings_df().empty
    db.set_setting("backup_keep", "1")
    for d in (2, 3):
        assert snapshots.run(date(2026, 1, d))["ok"]
    assert sorted(p.name for p in (tmp_path / "backups").iterdir()) == [
        "portfolio-2-mom-auto-2026-01-01.db", "portfolio-auto-2026-01-03.db"]

    # a file in the first profile's folder is never imported into another profile
    csv = tmp_path / "data" / "holdings.csv"
    csv.write_text("account,symbol,shares,price\nBrokerage,BND,5,70\n")
    here["pid"] = mom
    db.set_setting("watch_folder", str(tmp_path / "data"))
    r = autoimport.check()
    assert not r["ok"] and "the profile Me" in r["message"] and autoimport.check() is None
    assert list(db.holdings_df()["symbol"]) == ["VTI"]
    here["pid"] = "main"
    assert autoimport.check()["ok"] and list(db.holdings_df()["symbol"]) == ["BND"]

    # removing keeps the data, and the number isn't used again
    from pathlib import Path
    assert (Path(profiles.remove(dad)) / "portfolio.db").exists() and dad not in profiles.every()
    assert profiles.create("Dad") == "4-dad"
    with pytest.raises(ValueError):
        profiles.remove("main")
    (tmp_path / "data" / "profiles.json").write_text("broken")
    assert profiles.every() == {"main": "Me", "2-mom": "2-mom", "4-dad": "4-dad"}


def test_the_page_opens_the_profile_in_its_address(tmp_path, monkeypatch):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from core import profiles
    _empty_install(tmp_path, monkeypatch)
    db.set_setting("use_internet", "0")
    mom = profiles.create("Mom")
    app = str(Path(__file__).resolve().parent.parent / "app" / "main.py")

    def open_page(pid=None):
        at = AppTest.from_file(app, default_timeout=60)
        if pid:
            at.query_params["profile"] = pid
        at.run()
        assert not at.exception
        return at.session_state["_profile"]
    assert open_page() == "main"
    assert open_page(mom) == mom
    assert open_page() == mom  # the one used last
    assert open_page("../../x") == mom  # not a profile
    assert open_page("main") == "main"


def test_newer_coins_are_known():
    from core.classify import is_coin
    from core.prices import yahoo_candidates
    got = {r["Ticker"]: r["Suggested group"] for r in suggest_groups(["ALEO", "FORTH", "GRT", "USDS"], use_internet=False)}
    assert set(got.values()) == {"Crypto"} and all(is_coin(s) for s in got)
    assert yahoo_candidates("GRT", None) == ["GRT6719-USD"] and yahoo_candidates("USDS", "Crypto") == ["USDS33039-USD"]


def test_a_coin_that_shares_a_stocks_ticker(tmp_path, monkeypatch):
    from core import prices
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    # AMP and NU are held as coins; SPLT split 10 for 1; NEW has no price yet; STK moved normally; LOST has only a coin quote, which could be anything
    db.replace_holdings(1, pd.DataFrame({"symbol": ["AMP", "NU", "SPLT", "NEW", "STK", "LOST"], "shares": [1] * 6,
                                         "price": [0.0004, 0.01, 1000, 0, 100, 2], "avg_cost": [None] * 6}))
    with db.connect() as c:
        c.execute("INSERT OR IGNORE INTO groups(name) VALUES ('Crypto')")
    db.save_symbol_groups(pd.DataFrame({"symbol": ["NU"], "group": ["Crypto"]}))
    quotes = {"AMP": 480.0, "AMP-USD": 0.0005, "NU": 14.0, "NU-USD": 0.011, "SPLT": 100.0, "NEW": 50.0, "STK": 130.0, "LOST-USD": 2.2}
    res = prices.refresh_prices(fetch=lambda s: quotes.get(s))
    got = dict(zip(db.holdings_df()["symbol"], db.holdings_df()["price"]))
    assert got == {"AMP": 0.0005, "NU": 0.011, "SPLT": 1000, "NEW": 50, "STK": 130, "LOST": 2}
    assert res["kept"] == ["SPLT"] and res["coins"] == ["AMP"] and res["failed"] == ["LOST"] and res["updated"] == 4
    # A ticker in Crypto whose coin has no quote doesn't take the stock's price either
    quotes.pop("NU-USD")
    res = prices.refresh_prices(fetch=lambda s: quotes.get(s))
    assert "NU" in res["kept"] and dict(zip(db.holdings_df()["symbol"], db.holdings_df()["price"]))["NU"] == 0.011


def test_group_suggestions_check_the_price():
    stock = {"quoteType": "EQUITY", "country": "United States", "longName": "Ameriprise", "currentPrice": 480.0}
    coin = {"quoteType": "CRYPTOCURRENCY", "longName": "Amp USD", "regularMarketPrice": 0.0005}
    info = {"AMP": stock, "AMP-USD": coin, "ODD": stock, "LOST-USD": coin}
    def ask(prices):
        return {r["Ticker"]: r for r in suggest_groups(["AMP", "ODD", "LOST"], fetch=info.get, prices=prices)}
    r = ask({"AMP": 0.0004, "ODD": 0.01, "LOST": 0.0005})
    assert [r[s]["Suggested group"] for s in ("AMP", "ODD", "LOST")] == ["Crypto", None, "Crypto"]
    assert r["AMP"]["Name"] == "Amp USD" and "nowhere near" in r["ODD"]["Source"]
    r = ask({"AMP": 470.0})  # the stock itself
    assert [r[s]["Suggested group"] for s in ("AMP", "ODD", "LOST")] == ["US Stocks", "US Stocks", None]


def test_an_unclear_ticker_in_a_crypto_account_is_a_coin(tmp_path, monkeypatch):
    from core import prices
    from core.classify import likely_coins
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    ex, br = db.add_account("Exchange"), db.add_account("Broker")
    def hold(acct, *syms, price=8.0):
        db.replace_holdings(acct, pd.DataFrame({"symbol": syms, "shares": [1.0] * len(syms), "price": [price] * len(syms), "avg_cost": [None] * len(syms)}))
    def nmr(quotes):
        res = prices.refresh_prices(fetch=lambda s: quotes.get(s))
        return dict(zip(db.holdings_df()["symbol"], db.holdings_df()["price"]))["NMR"], res
    both = {"NMR": 8.7, "NMR-USD": 7.0}

    hold(ex, "SOL", "ADA", "LTC", "NMR")
    assert likely_coins(db.holdings_df()) == {"NMR"}
    price, res = nmr(both)
    assert price == 7.0 and res["coins"] == ["NMR"] and res["kept"] == []
    hold(ex, "SOL", "ADA", "LTC", "NMR", price=8.7)      # the stock's price was saved before, and the group is right now
    with db.connect() as c:
        c.execute("INSERT OR IGNORE INTO groups(name) VALUES ('Crypto')")
    db.save_symbol_groups(pd.DataFrame({"symbol": ["NMR"], "group": ["Crypto"]}))
    assert nmr(both)[0] == 7.0
    db.save_symbol_groups(pd.DataFrame({"symbol": ["NMR"], "group": [None]}))
    hold(ex, "SOL", "ADA", "LTC", "NMR")
    price, res = nmr({"NMR": 8.7})                        # no coin of that name: as before
    assert price == 8.7 and not res["coins"] and not res["kept"]

    hold(br, "NMR", "VTI")                                # also in a brokerage account: could be the stock
    assert likely_coins(db.holdings_df()) == set() and nmr(both)[0] == 8.7
    hold(br, "VTI")
    for others in (("SOL", "ADA", "VTI"), ("SOL", "ADA"), ("SOL", "ADA", "LTC", "AAA", "BBB", "CCC"), ("BTC", "ETH", "IBIT", "SOL")):
        hold(ex, "NMR", *others)
        assert "NMR" not in likely_coins(db.holdings_df()), others


def test_group_suggestion_for_a_likely_coin():
    info = {"NMR": {"quoteType": "EQUITY", "country": "Japan", "longName": "Nomura", "currentPrice": 8.7},
            "NMR-USD": {"quoteType": "CRYPTOCURRENCY", "longName": "Numeraire USD", "regularMarketPrice": 7.0}}
    def ask(info, likely):
        return suggest_groups(["NMR"], fetch=info.get, prices={"NMR": 7.1}, likely=likely)[0]["Suggested group"]
    assert ask(info, {"NMR"}) == "Crypto" and ask(info, set()) == "International Stocks"
    assert ask({"NMR": info["NMR"]}, {"NMR"}) == "International Stocks"


def test_ticker_names(tmp_path, monkeypatch):
    from datetime import date, timedelta
    from core import names
    _empty_install(tmp_path, monkeypatch)
    a, b = db.add_account("Broker", None), db.add_account("Coins", None)
    row = lambda s, p: dict(symbol=s, shares=1, price=p, avg_cost=None)  # noqa: E731
    db.replace_holdings(a, pd.DataFrame([row("VTI", 300), row("BTC", 40), row("ACME", 50), row("GONE", 5)]))
    db.replace_holdings(b, pd.DataFrame([row("ETH", 3000), row("SOL", 150), row("ADA", 1), row("LTC", 90), row("NMR", 9)]))
    yahoo = {"ACME": dict(longName="Acme Inc.", quoteType="EQUITY", regularMarketPrice=52),
             "NMR": dict(longName="Nomura Holdings", quoteType="EQUITY", regularMarketPrice=8),
             "NMR-USD": dict(longName="Numeraire USD", quoteType="CRYPTOCURRENCY", regularMarketPrice=9.1),
             "GONE": dict(quoteType="NONE")}
    asked = []
    fetch = lambda s: (asked.append(s), yahoo.get(s))[1]  # noqa: E731
    h = db.holdings_df()
    assert names.missing(h) == ["ACME", "GONE", "NMR"] and names.missing(h, b) == ["NMR"]
    names.look_up(h, ["ACME"], fetch=lambda s: None)  # offline: try again later
    assert names.missing(h) == ["ACME", "GONE", "NMR"]
    assert names.look_up(h, names.missing(h), fetch=fetch) == 2 and "NMR" not in asked
    n = names.names(h)
    assert (n["ACME"], n["NMR"], n["GONE"], n["ETH"]) == ("Acme Inc.", "Numeraire", "", "Ethereum") and "Grayscale" in n["BTC"]
    assert names.missing(h) == [] and names.missing(h, today=date.today() + timedelta(days=40)) == ["GONE"]
    # moved into Crypto it's looked up again, as a coin first
    yahoo["ACME-USD"] = dict(shortName="Acme Coin USD", quoteType="CRYPTOCURRENCY", regularMarketPrice=50)
    with db.connect() as c:
        c.execute("INSERT OR IGNORE INTO groups(name) VALUES ('Crypto')")
    db.save_symbol_groups(pd.DataFrame([dict(symbol="ACME", group="Crypto")]))
    h = db.holdings_df()
    assert names.missing(h) == ["ACME"] and names.look_up(h, ["ACME"], fetch=fetch) and names.names(h)["ACME"] == "Acme Coin"


# ---------- 1.17.0: one account choice, coins, new day ----------
def test_a_coins_trade_has_enough_decimals_and_a_full_sale_its_exact_shares():
    from core.rebalance import share_decimals
    assert [share_decimals(p) for p in (0.0045, 5, 100, 300, 90000, 1e9)] == [4, 4, 4, 5, 7, 8]
    h = pd.DataFrame([dict(symbol="BTC", group="BTC", shares=0.01234567, price=90000.0, avg_cost=None, value=0.01234567 * 90000),
                      dict(symbol="SGB", group="SGB", shares=1234.56789, price=0.0045, avg_cost=None, value=1234.56789 * 0.0045)])
    t = symbol_trades({"SGB": -1234.56789 * 0.0045, "BTC": 100.0}, h, account="A", tax_type="taxable", preferred={"BTC": "BTC", "SGB": "SGB"}).set_index("Symbol")
    assert t.loc["SGB", "Est. shares"] == 1234.56789
    assert t.loc["BTC", "Est. shares"] == 0.0011111 and abs(t.loc["BTC", "Est. shares"] * 90000 - 100) < 0.01


def test_prices_under_a_dollar_show_their_digits():
    from core import summary
    assert [summary.price_text(x) for x in (1234.5, 1, 0.5, 0.0045, 0.00451234, 0)] == ["$1,234.50", "$1.00", "$0.50", "$0.0045", "$0.004512", "$0.00"]
    assert [summary.shares_text(x) for x in (2, 1234.5, 0.0011111)] == ["2.0000", "1,234.5000", "0.0011111"]
    assert [summary.shares_text(x, whole_shares=True) for x in (1200, 0.0011111)] == ["1,200", "0.0011111"]
    h = lambda p, c=None: pd.DataFrame([dict(price=p, avg_cost=c)])
    assert summary.small_prices(h(0.0045)) and summary.small_prices(h(5.0, 0.123)) and not summary.small_prices(h(0.29, 0.57))
    assert not summary.small_prices(h(12.3456)) and not summary.small_prices(h(None))


def test_holdings_of_all_accounts_add_up_by_ticker():
    from core import summary
    h = pd.DataFrame([dict(account="A", symbol="VTI", shares=10, price=300.0, avg_cost=200.0, value=3000.0),
                      dict(account="B", symbol="VTI", shares=30, price=300.0, avg_cost=240.0, value=9000.0),
                      dict(account="A", symbol="BND", shares=5, price=70.0, avg_cost=60.0, value=350.0),
                      dict(account="B", symbol="BND", shares=5, price=70.0, avg_cost=None, value=350.0),
                      dict(account="B", symbol="NEW", shares=5, price=None, avg_cost=10.0, value=0.0)])
    t = summary.combine_holdings(h).set_index("symbol")
    assert t.loc["VTI", ["shares", "price", "avg_cost", "value", "accounts"]].tolist() == [40, 300, 230, 12000, "A, B"]
    assert t.loc["BND", "value"] == 700 and pd.isna(t.loc["BND", "avg_cost"]) and pd.isna(t.loc["NEW", "price"])
    assert summary.combine_holdings(h.iloc[0:0]).empty


@pytest.fixture()
def two_accounts(tmp_path, monkeypatch):
    """An app with a ticker account A (with a small leftover), a group-less B like it, and C, which isn't rebalanced."""
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    from core import db as _db
    from conftest import _real_init_db
    monkeypatch.setattr(_db, "init_db", _real_init_db)
    _empty_install(tmp_path, monkeypatch)
    _db.set_setting("use_internet", "0")
    _db.set_setting("min_holding", "100")
    ids = [_db.add_account(n, None, "taxable") for n in ("A", "B", "C")]
    row = lambda s, n, p: dict(symbol=s, shares=n, price=p, avg_cost=None)
    _db.replace_holdings(ids[0], pd.DataFrame([row("VTI", 10, 300.0), row("BND", 10, 100.0), row("JUNK", 1, 50.0)]))
    _db.replace_holdings(ids[1], pd.DataFrame([row("VTI", 5, 300.0)]))
    _db.replace_holdings(ids[2], pd.DataFrame([row("SGOV", 10, 100.0)]))
    with _db.connect() as c:
        c.execute("UPDATE accounts SET target_by = 'ticker'")
        c.execute("UPDATE accounts SET excluded = 1 WHERE id = ?", (ids[2],))
    for i in ids[:2]:
        _db.save_ticker_targets(_db.account_scope(i), {"VTI": 60, "BND": 40})
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app" / "main.py"), default_timeout=60).run()
    assert not at.exception
    return at, ids


def _pick(at, name):
    at.selectbox(key="acct_pick").select(name).run()
    assert not at.exception


def test_the_sidebar_account_sets_every_tab(two_accounts):
    at, ids = two_accounts
    assert at.selectbox(key="acct_pick").options == ["All accounts", "A", "B", "C"]
    every = next(t.value for t in at.dataframe if "accounts" in t.value.columns).set_index("symbol")
    assert every.loc["VTI", "accounts"] == "A, B" and every.loc["VTI", "value"] == 4500 and "SGOV" in every.index
    assert any("in all accounts add up to by sector" in c.value for c in at.caption)
    _pick(at, "C")
    assert sum("C isn't rebalanced" in x.value for x in at.info) == 2          # on Rebalance and Targets
    assert any("holdings in C add up" in c.value for c in at.caption)
    assert not any("accounts" in t.value.columns for t in at.dataframe)


def test_cash_to_add_and_copied_targets_stay_with_their_account(two_accounts):
    at, ids = two_accounts
    a, b = ids[:2]
    at.number_input(key=f"dep_{a}").set_value(500.0).run()
    _pick(at, "A")
    at.selectbox(key=f"copy_from_acct:{a}").select("B").run()
    _pick(at, "B")
    assert at.selectbox(key=f"copy_from_acct:{b}").value == "(no)"
    _pick(at, "All accounts")
    assert at.number_input(key=f"dep_{a}").value == 500.0 and at.number_input(key=f"dep_{b}").value == 0.0


def test_current_percent_on_targets_leaves_out_ignored_holdings(two_accounts):
    at, _ = two_accounts
    _pick(at, "A")
    t = next(t.value for t in at.dataframe if list(t.value.columns) == ["Ticker", "Current %", "Target %"]).set_index("Ticker")
    assert t["Current %"].to_dict() == {"VTI": 75.0, "BND": 25.0, "JUNK": 0.0}


def test_a_long_share_count_gets_a_wide_enough_column():
    from core import summary
    assert summary.shares_width(pd.Series([50, 100, 0.05, None])) is None
    assert summary.shares_width(pd.Series([])) is None
    assert summary.shares_width(pd.Series([50, 60, 250123.4567])) == 108
    assert summary.shares_width(pd.Series([1, 0.0134447])) == 100


def test_prices_are_refreshed_again_on_a_new_day(two_accounts, monkeypatch):
    from core import db as _db, prices
    at, _ = two_accounts
    asked = []
    monkeypatch.setattr(prices, "refresh_prices", lambda *a, **k: asked.append(1) or dict(updated=[], failed=[], error=None, kept=[], coins=[]))
    _db.set_setting("use_internet", "1")
    _db.set_setting("auto_refresh_prices", "1")
    at.session_state["sector_auto_done"] = {}
    at.run()
    at.run()
    assert len(asked) == 1
    at.session_state["auto_refreshed"] = ("2026-01-01", True)  # the app was left open since then
    at.session_state["_new_day"] = True  # the page's own check found the new day
    at.run()
    assert len(asked) == 2 and not at.exception
    at.run()  # the first use that day gets newer ones, once
    at.run()
    assert len(asked) == 3


def test_prices_shown_as_text_keep_their_exact_number_unless_edited():
    import re
    from core import summary
    before = pd.Series([0.00451234, 90000.123, None, 5.0])
    shown = pd.Series([None if pd.isna(x) else summary.price_text(x) for x in before], dtype=object)
    assert shown.tolist()[:2] == ["$0.004512", "$90,000.12"]
    edited = pd.concat([shown.drop(3), pd.Series(["0.0051", "$1,200.5", ""], index=[4, 5, 6])])
    out = summary.typed_prices(edited, before)
    assert out.dropna().tolist() == [0.00451234, 90000.123, 0.0051, 1200.5] and list(out.index) == [0, 1, 2, 4, 5, 6]
    assert summary.typed_prices(pd.Series(["$0.0046"]), before)[0] == 0.0046
    assert all(re.match(summary.PRICE_TYPED, x) for x in ("", "5", "$1,234.50", ".5", "0.0045"))
    assert not any(re.match(summary.PRICE_TYPED, x) for x in ("-5", "abc", "$", ".", "1.2.3"))


def _after(cur, tg, cash, threshold):
    changes, _ = plan_group_trades(cur, tg, cash_in=cash, mode="deposits", threshold=threshold)
    assert all(v >= 0 for v in changes.values()) and abs(sum(changes.values()) - cash) < 0.01
    total = float(cur.sum()) + cash
    return {g: (float(cur.get(g, 0.0)) + changes.get(g, 0.0)) / total * 100 - tg.get(g, 0.0) for g in {*tg, *cur.index}}


def test_the_in_band_amount_really_gets_everything_within_the_threshold():
    import random
    # made-up: 1,000 + 300 = 1,300. The band's edge is 48% for BTC (624: buys 224) and 28% for ETH (364: buys 74), 298 of the 300.
    cur, tg = pd.Series(dict(BTC=400.0, ETH=290.0, SOL=180.0, ADA=130.0)), dict(BTC=50, ETH=30, SOL=12, ADA=8)
    assert cash_needed(cur, tg, 2)["in_band"] == pytest.approx(300)
    out = _after(cur, tg, 300, 2)
    assert out["BTC"] == pytest.approx(-1.92, abs=0.01) and out["ETH"] == pytest.approx(-1.92, abs=0.01)
    rnd = random.Random(1)
    for _ in range(300):
        parts = [rnd.randint(5, 40) for _ in range(rnd.randint(3, 7))]
        tg = {f"T{i}": x * 100 / sum(parts) for i, x in enumerate(parts)}
        cur = pd.Series({g: x * rnd.uniform(0.5, 1.5) * 10 for g, x in tg.items()})
        for threshold in (1, 2, 5):
            need = cash_needed(cur, tg, threshold)["in_band"]
            if need:
                assert max(abs(x) for x in _after(cur, tg, need, threshold).values()) <= threshold + 1e-6
        _after(cur, tg, 5, 2)          # too little, and more than enough
        _after(cur, tg, 100000, 2)


def test_use_this_amount_lands_within_the_threshold_on_screen(two_accounts):
    from core import db as _db
    at, (a, *_) = two_accounts
    _db.replace_holdings(a, pd.DataFrame([dict(symbol=s, shares=v, price=1.0, avg_cost=None)
                                          for s, v in (("VTI", 401.13), ("BND", 290.0), ("VXUS", 180.0), ("GLD", 131.0))]))
    _db.save_ticker_targets(_db.account_scope(a), {"VTI": 50, "BND": 30, "VXUS": 12, "GLD": 8})
    _db.set_setting("drift_threshold", "2")
    _db.set_setting("min_trade", "1")
    _pick(at, "A")
    at.radio(key="mode_label").set_value(next(o for o in at.radio(key="mode_label").options if o.startswith("Buy only"))).run()
    at.button(key=f"use_{a}_Get everything within ±2 pts").click().run()
    assert not at.exception and at.number_input(key=f"dep_{a}").value > 100
    t = next(t.value for t in at.dataframe if "Status" in t.value.columns)
    drift = next(c for c in t.columns if c.startswith("Drift"))
    after = [float(str(x).split("→")[-1].replace("−", "-").replace("+", "")) for x in t[drift]]
    assert len(after) == 4 and max(abs(x) for x in after) <= 2.0


def test_a_traditional_ira_is_kept_through_every_way_to_save_it(tmp_path, monkeypatch):
    from core import autoimport
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    i = db.add_account("Old 401k", None, "traditional")
    df = db.accounts_df()
    assert df.set_index("id").loc[i, "tax_type"] == "traditional" and "tax_deferred" not in df
    df["whole_shares"] = df["id"] == i
    db.save_accounts(pd.concat([df, pd.DataFrame([dict(name="New one", tax_type="traditional")])]))
    out = db.accounts_df().set_index("name")
    assert out.loc[["Old 401k", "New one"], "tax_type"].tolist() == ["traditional"] * 2
    assert out.loc["Old 401k", "whole_shares"] == 1 and out["whole_shares"].sum() == 1
    db.save_accounts(db.accounts_df().drop(columns="whole_shares").assign(tax_type="taxable"))
    out = db.accounts_df().set_index("name")
    assert set(out["tax_type"]) == {"taxable"} and out.loc["Old 401k", "whole_shares"] == 1
    names = {"Roth IRA": "roth", "Rollover IRA": "traditional", "Traditional IRA": "traditional", "IRA": "traditional", "Mira": "taxable", "Joint": "taxable"}
    assert {n: autoimport.guess_tax_type(n) for n in names} == names


def test_a_traditional_ira_trades_like_a_roth():
    from core.rebalance import wash_sales
    h = pd.DataFrame([dict(symbol="VTI", group="US", shares=10.0, price=100.0, avg_cost=120.0, value=1000.0)])
    sell = symbol_trades({"US": -200.0}, h, account="IRA", tax_type="traditional", preferred={})
    assert sell.iloc[0]["Tax"] == "Traditional" and pd.isna(sell.iloc[0]["Est. gain ($)"]) and "no tax" in sell.iloc[0]["Note"]
    taxed = symbol_trades({"US": -200.0}, h, account="Joint", tax_type="taxable", preferred={})
    buy = symbol_trades({"US": 200.0}, h, account="IRA", tax_type="traditional", preferred={})
    w, = wash_sales([("Joint", "taxable", taxed), ("IRA", "traditional", buy)])
    assert w["roth"] and w["loss"] == pytest.approx(40)


def test_whole_share_trades_are_whole_and_paid_for():
    from core.rebalance import whole_share_trades
    # made-up: sell 3.5 VTI at 100 and buy 350 of BND at 70. Whole: 3 VTI sold for 300, which pays for 4 BND (280).
    h = pd.DataFrame([dict(symbol="VTI", group="US", shares=10.0, price=100.0, avg_cost=80.0, value=1000.0),
                      dict(symbol="BND", group="Bonds", shares=1.0, price=70.0, avg_cost=None, value=70.0)])
    t = symbol_trades({"US": -350.0, "Bonds": 350.0}, h, account="A", tax_type="taxable", preferred={})
    out = whole_share_trades(t, h).set_index("Symbol")
    assert out.loc["VTI", ["Est. shares", "Amount ($)", "Est. gain ($)"]].tolist() == [3, -300, 60]
    assert out.loc["BND", ["Est. shares", "Amount ($)"]].tolist() == [4, 280]
    assert whole_share_trades(t, h, cash_in=60).set_index("Symbol").loc["BND", "Est. shares"] == 5        # 360 pays for 5
    assert whole_share_trades(t, h, exempt=lambda s: s == "BND").set_index("Symbol").loc["BND", "Amount ($)"] == 300
    assert whole_share_trades(symbol_trades({"Bonds": 50.0}, h, account="A", tax_type="roth", preferred={}), h, cash_in=50).empty
    all_of_it = symbol_trades({"US": -955.0}, h.assign(shares=[9.55, 1.0], value=[955.0, 70.0]), account="A", tax_type="roth", preferred={})
    assert whole_share_trades(all_of_it, h.assign(shares=[9.55, 1.0])).iloc[0]["Est. shares"] == pytest.approx(9.55)


def test_use_this_amount_works_with_a_minimum_trade_and_whole_shares():
    import random
    from core.rebalance import cash_that_works, fit_min_trade, whole_buys
    rnd, raised = random.Random(3), 0
    for n in range(300):
        parts = [rnd.randint(3, 40) for _ in range(rnd.randint(3, 9))]
        tg = {f"T{i}": x * 100 / sum(parts) for i, x in enumerate(parts)}
        cur = pd.Series({g: x * rnd.uniform(0.6, 1.4) * 12 for g, x in tg.items()})
        prices = {g: rnd.uniform(5, 40) for g in tg} if n % 3 == 0 else None
        start = cash_needed(cur, tg, 2)["in_band"]
        if not start:
            continue
        cash = cash_that_works(cur, tg, 2, start, 20, prices)
        assert cash >= start - 1e-6 and cash == round(cash, 2)
        raised += cash > start + 0.02
        buys = fit_min_trade(plan_group_trades(cur, tg, cash_in=cash, mode="deposits", threshold=2)[0], cur, 20)
        buys = whole_buys(buys, prices, cash, 20) if prices else buys
        after = {g: cur[g] + buys.get(g, 0) for g in tg}
        assert max(abs(v / sum(after.values()) * 100 - tg[g]) for g, v in after.items()) <= 2.001, (n, start, cash)
    assert raised > 10


def test_share_classes_use_yahoos_dash():
    from core.classify import yahoo_ids
    from core.prices import yahoo_candidates
    assert yahoo_ids("BRK.B") == ["BRK-B", "BRK.B"] and yahoo_ids("brk/b") == ["BRK-B"]
    assert yahoo_ids("VOD.L")[1] == "VOD.L" and yahoo_ids("SHOP.TO") == ["SHOP.TO"] and yahoo_ids("VTI") == ["VTI"]
    assert yahoo_candidates("BRK.B", None)[0] == "BRK-B"


def test_each_tickers_sector_data_has_its_own_age(tmp_path, monkeypatch):
    from core import sectors
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    sectors.refresh(["VOO", "NVDA"], fetch=lambda s: {"technology": 1.0})
    with db.connect() as c:
        c.execute("UPDATE sector_data SET updated_at = '2026-01-01T09:00:00' WHERE symbol = 'VOO'")
    assert sectors.stale(["VOO", "NVDA", "XYZ"], 30) == ["VOO"] and sectors.stale(["VOO"], 0) == []
    assert sectors.last_updated(["VOO", "NVDA"]).startswith("2026-01-01") and sectors.last_updated(["XYZ"]) is None


def test_a_short_position_is_mentioned():
    rows, warns = parse_holdings_csv("account,symbol,shares,price\nBrokerage,VTI,12,1\nBrokerage,GME,-3,20\n")
    assert rows["symbol"].tolist() == ["VTI"] and any("GME" in w and "negative" in w for w in warns)


def test_whole_shares_and_the_ira_show_on_rebalance(two_accounts):
    from core import db as _db
    at, (a, *_) = two_accounts
    df = _db.accounts_df()
    df.loc[df["id"] == a, ["tax_type", "whole_shares"]] = ["traditional", 1]
    _db.save_accounts(df)
    _pick(at, "A")
    at.number_input(key=f"dep_{a}").set_value(777.0).run()
    assert not at.exception and any("A :gray[· Traditional" in s.value for s in at.subheader)
    t = next(t.value for t in at.dataframe if "Est. shares" in t.value.columns)
    assert len(t) and all(float(x) == int(x) for x in t["Est. shares"]) and t["Amount ($)"].sum() <= 777
    at.radio(key="mode_label").set_value(next(o for o in at.radio(key="mode_label").options if o.startswith("Buy only"))).run()
    assert not at.exception


def test_every_link_to_a_tab_is_known():
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "app" / "main.py").read_text(encoding="utf-8")
    links = src.split("TAB_LINKS = ")[1].split("\n")[0]
    import re
    assert set(re.findall(r"\?go=(tab-[a-z]+)", src)) <= set(re.findall(r'"(tab-[a-z]+)"', links))


def test_a_stock_without_the_latest_day_gets_its_live_price():
    from core import prices
    days = pd.to_datetime(["2026-03-06", "2026-03-08", "2026-03-09"])
    close = pd.DataFrame({"VTI": [100.0, None, None], "BND": [70.0, None, 71.0], "BTC-USD": [1000.0, 1010.0, None], "FUND": [10.0, None, None]}, index=days)

    class Yahoo:
        asked = []
        def download(self, *a, **k):
            return pd.concat({"Close": close}, axis=1)
        def Ticker(self, s):  # noqa: N802
            Yahoo.asked.append(s)
            return type("T", (), {"info": {"regularMarketPrice": 101.5} if s == "VTI" else {"previousClose": 9.0}})
    out = prices._batch_last_close(Yahoo(), list(close), today="2026-03-09")
    assert out == {"VTI": 101.5, "BND": 71.0, "BTC-USD": 1010.0, "FUND": 10.0} and sorted(Yahoo.asked) == ["FUND", "VTI"]
    ny = lambda t: pd.Timestamp(t, tz="America/New_York")
    assert prices.market_day(ny("2026-03-09 09:00")) == "2026-03-06" and prices.market_day(ny("2026-03-09 10:00")) == "2026-03-09"
    assert prices.market_day(ny("2026-03-08 12:00")) == "2026-03-06"


def test_share_classes_written_differently_are_the_same_ticker(tmp_path, monkeypatch):
    from core import autoimport, summary
    from core.rebalance import wash_sales
    h = pd.DataFrame([dict(symbol=s, group="US", shares=2.0, price=100.0, avg_cost=120.0, value=200.0, account=a) for s, a in (("BRK.B", "A"), ("BRK-B", "B"))])
    sell = symbol_trades({"US": -100.0}, h[:1], account="A", tax_type="taxable", preferred={})
    buy = symbol_trades({"US": 100.0}, h[1:], account="B", tax_type="roth", preferred={})
    assert len(wash_sales([("A", "taxable", sell), ("B", "roth", buy)])) == 1
    one = summary.combine_holdings(h)
    assert one[["symbol", "shares", "accounts"]].values.tolist() == [["BRK.B", 4, "A, B"]]
    assert summary.as_held({"BRK-B": 5.0, "BRK.B": 1.0, "VTI": 2.0}, {"BRK.B"}) == {"BRK.B": 6.0, "VTI": 2.0}
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    db.save_ticker_targets("acct:1", {"BRK.B": 100})
    rows, _ = parse_holdings_csv("account,symbol,shares,price\nBrokerage,BRK-B,3,400\nBrokerage,VTI,1,300\n")
    autoimport.apply_import(rows.assign(account_id=1))
    assert set(db.holdings_df(1)["symbol"]) == {"BRK.B", "VTI"}
    for scope in ("acct:1", db.COMBINED_SCOPE):  # a target typed the other way is for the shares held
        db.save_ticker_targets(scope, {"BRK-B": 60, "VTI": 40})
        assert db.get_ticker_targets(scope) == {"BRK.B": 60, "VTI": 40}
    db.save_ticker_targets("acct:2", {"BRK-B": 100})
    assert db.get_ticker_targets("acct:2") == {"BRK-B": 100}  # not held there: as typed


def test_options_are_named_and_retirement_plans_are_traditional():
    from core.autoimport import guess_tax_type
    text = "Symbol,Quantity,Last Price\nVTI,10,200\nF250117C12,2,3\n-AAPL250117C200,-1,3\nAAPL 01/17/2025 200.00 C,1,2\n"
    rows, warns = parse_holdings_csv(text)
    assert rows["symbol"].tolist() == ["VTI"] and any("3 options" in w for w in warns) and not any("total, pending" in w for w in warns)
    names = {"401(k)": "traditional", "Work 401k": "traditional", "403(b)": "traditional", "IRA Brokerage": "traditional", "Roth 401(k)": "roth", "Mirage": "taxable"}
    assert {n: guess_tax_type(n) for n in names} == names


def test_an_import_asks_about_a_missing_deposit_on_screen(two_accounts):
    from core import autoimport, db as _db
    at, (a, *_) = two_accounts
    rows, _ = parse_holdings_csv("account,symbol,shares,price\nA,VTI,12,300\nA,BND,10,100\nA,JUNK,1,50\nA,CASH,0,1\n")
    autoimport.apply_import(rows.assign(account_id=a))
    at.run()
    yes = next(b for b in at.button if b.label == "Yes, add a deposit")
    yes.click().run()
    assert not at.exception and not any(b.label == "Yes, add a deposit" for b in at.button)
    with _db.connect() as c:
        assert [tuple(r) for r in c.execute("SELECT type, amount FROM activity")] == [("deposit", 600.0)]


def test_hourly_refresh_waits_until_nobody_uses_the_page(two_accounts, monkeypatch):
    from core import db as _db, prices
    at, _ = two_accounts
    asked = []
    monkeypatch.setattr(prices, "refresh_prices", lambda *a, **k: asked.append(1) or dict(updated=[], failed=[], error=None, kept=[], coins=[]))
    _db.set_setting("use_internet", "1")
    _db.set_setting("auto_refresh_prices", "1")
    at.session_state["sector_auto_done"] = {}
    at.run()
    at.session_state["_refresh_now"] = True
    at.run()
    at.run()
    assert len(asked) == 2 and not at.exception


def test_targets_that_show_as_100_are_accepted():
    from core.rebalance import adds_up, cash_needed, plan_group_trades
    assert adds_up(99.99) and adds_up(16.67 * 6) and not adds_up(99.9) and not adds_up(100.1)
    thirds, cur = {"A": 33.33, "B": 33.33, "C": 33.33}, pd.Series({"A": 600.0, "B": 300.0, "C": 0.0})
    changes, _ = plan_group_trades(cur, thirds, cash_in=100)
    assert sum(changes.values()) == pytest.approx(100) and changes["C"] == pytest.approx(1000 / 3)
    assert cash_needed(cur, thirds)["exact"] == pytest.approx(900)


def test_a_loss_is_never_more_than_everything():
    from core import summary
    h = pd.DataFrame({"symbol": ["A", "B"], "shares": [1.0, 1.0], "price": [1e-9, 1.0], "avg_cost": [0.1741, 1.0]})
    r = summary.total_return(h)
    assert r["pct_text"][0] == "−100.0%" and r["gain_text"][0] == "−$0.17" and r["pct"].min() >= -1
    assert (r["gain_text"][1], r["pct_text"][1]) == ("$0.00", "0.0%")


def test_tiny_share_counts_are_written_out():
    from core import summary
    s = pd.Series([3.9e-7, 12.5, 100.0])
    assert summary.tiny_shares(s) and not summary.tiny_shares(s[1:])
    text = s.map(summary.count_text)
    assert list(text) == ["0.00000039", "12.5", "100"]
    assert list(summary.typed_prices(text, s, summary.count_text)) == list(s)
    assert summary.price_width(pd.Series([12.0])) is None and summary.price_width(pd.Series([123456.78])) > 100


def test_add_or_update_import_notes_money_that_came(tmp_path, monkeypatch):
    from core import activity
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "p.db"))
    db.init_db()
    a = db.add_account("Upd")
    rows = lambda *x: pd.DataFrame([dict(symbol=s, shares=n, price=100.0, avg_cost=None) for s, n in x])  # noqa: E731
    db.replace_holdings(a, rows(("VTI", 10), ("BND", 10)))
    db.upsert_holdings(a, rows(("VTI", 11)))                      # moved from waiting rows: not asked
    assert not activity.unexplained()
    db.upsert_holdings(a, rows(("VTI", 16)), imported=True)       # BND isn't in the file, and stays
    assert [x["amount"] for x in activity.unexplained()] == [500]


def test_market_holidays():
    from datetime import date
    from core import prices
    assert sorted(prices.market_holidays(2026)) == [date(2026, *d) for d in ((1, 1), (1, 19), (2, 16), (4, 3), (5, 25), (6, 19), (7, 3), (9, 7), (11, 26), (12, 25))]
    assert sorted(prices.market_holidays(2027)) == [date(2027, *d) for d in ((1, 1), (1, 18), (2, 15), (3, 26), (5, 31), (6, 18), (7, 5), (9, 6), (11, 25), (12, 24))]
    assert date(2021, 12, 31) not in prices.market_holidays(2021) and not {d for d in prices.market_holidays(2022) if d.month == 1 and d.day < 17}
    assert prices.market_day(pd.Timestamp("2027-01-01 12:00", tz="America/New_York")) == "2026-12-31"
    assert prices.market_day(pd.Timestamp("2027-01-04 09:00", tz="America/New_York")) == "2026-12-31"


def test_hsa_and_529_are_guessed_to_have_no_tax():
    from core.autoimport import guess_tax_type
    assert {guess_tax_type(n) for n in ("HSA", "Fidelity HSA (1234)", "529 plan", "Coverdell ESA")} == {"roth"}
    assert guess_tax_type("Account 5290") == "taxable"


def test_onedrive_copies_are_found(tmp_path, monkeypatch):
    from core import snapshots
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "portfolio.db"))
    for n in ("portfolio.db", "portfolio-LAPTOP-7.db", "portfolio-LAPTOP-7-2.db", "portfolio-before-restore-2026-01-01-120000.db", "portfolio-auto-2026-01-01.db",
              "portfolio-2-mom-auto-2026-01-01.db", "portfolio-backup-2026-01-01.db", "portfolio-2026-01-01.db", "portfolio-LAPTOP.db-journal"):
        (tmp_path / n).write_bytes(b"")
    assert [n for n, _ in snapshots.conflict_copies()] == ["portfolio-LAPTOP-7-2.db", "portfolio-LAPTOP-7.db"]


def test_table_filter():
    from core.summary import matches_filter
    h = pd.DataFrame({"symbol": ["VTI", "BND", "ZZZ"], "name": ["Vanguard Total Stock", "Vanguard Total Bond", None]})
    groups = pd.Series(["US Stocks", "Bonds", "Unassigned"])
    found = lambda text: list(h["symbol"][matches_filter(text, h["symbol"], h["name"], groups)])  # noqa: E731
    assert found("") == found("  ") == ["VTI", "BND", "ZZZ"]
    assert found("vti") == ["VTI"] and found("vanguard bond") == ["BND"] and found("us stocks") == ["VTI"]
    assert found("unassigned") == ["ZZZ"] and found("nothing") == []
    assert list(matches_filter("x", h["symbol"].iloc[:0], h["name"].iloc[:0])) == []

"""Robinhood's realized gain/loss report: an Excel file that fills in the gain of sells on the Activity tab. All data is made up."""
import io
import os
import zipfile
from datetime import date

import pytest

from core import activity, autoimport, db, gains

HEAD = ["Close Date", "Rec type", "Open Date", "Security", "CoT", "Shares Sold", "Proceeds", "Book Cost", "WS Cost Adj", "Cost",
        "ST Gain/Loss", "LT Gain/Loss", "OR Gain/Loss", "Trading Method", "Settled"]


@pytest.fixture
def app(tmp_path, monkeypatch):
    (tmp_path / "data" / "imports").mkdir(parents=True)
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "data" / "portfolio.db"))
    db.init_db()
    db.add_account("Brokerage", "1234", "taxable")
    db.add_account("Second", "5678", "taxable")
    return tmp_path / "data" / "imports"


def account(name):
    return int(db.accounts_df().set_index("name").loc[name, "id"])


def lot(closed, settled, security, shares, proceeds, st=None, lt=None, kind=None):
    return [closed, kind, closed, security, "US", shares, proceeds, 1, None, 1, st, lt, None, None, settled]


def xlsx(*rows, head=HEAD) -> bytes:
    """A small Excel file as Robinhood writes them: dates as numbers, text in a shared list, most cells without their place."""
    shared, body = [], []
    for row in [head, *rows]:
        cells = []
        for x in row:
            if x is None:
                cells.append("<c/>")
            elif isinstance(x, date):
                cells.append(f"<c><v>{(x - date(1899, 12, 30)).days}</v></c>")
            elif isinstance(x, str):
                shared.append(x)
                cells.append(f'<c t="s"><v>{len(shared) - 1}</v></c>')
            else:
                cells.append(f"<c><v>{x}</v></c>")
        body.append(f"<row>{''.join(cells)}</row>")
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{''.join(body)}</sheetData></worksheet>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>{''.join(f'<si><t>{x}</t></si>' for x in shared)}</sst>")
    return out.getvalue()


REPORT = xlsx(
    lot(date(2026, 3, 2), date(2026, 3, 3), "EXAMPLE FUND (VTI)", 1, 300, st=10.5),
    lot(date(2026, 3, 2), date(2026, 3, 3), "EXAMPLE FUND (VTI)", 0.5, 150, lt=-20.25),
    lot(date(2026, 3, 2), date(2026, 3, 3), "EXAMPLE FUND (VTI)", 0.5, None, lt=4.25, kind="Wash Sale Adj"),
    lot(date(2026, 4, 1), date(2026, 4, 2), "EXAMPLE CORP (BRK-B)", 2, 800, lt=100),
    lot(date(2026, 5, 1), date(2026, 5, 4), "NOT RECORDED (GME)", 1, 20, st=5),
    [None] * 15, [None, None, None, "Total:", None, None, 1270, "1,000.50", None, 1, 1, 1, None, None, None])


def sell(day, symbol, amount, shares, acct="Brokerage", gain=None):
    activity.add(day, account(acct), "sell", amount, symbol=symbol, shares=shares, gain=gain)


def saved():
    e = activity.entries()
    return {(r.symbol, int(r.account_id)): (None if r.gain != r.gain else r.gain) for r in e.itertuples()}


def put(path, data, later=0):
    path.write_bytes(data)
    t = path.stat().st_mtime + later
    os.utime(path, (t, t))


def test_a_report_is_added_up_by_sell():
    sells = gains.parse(REPORT)
    assert [(s["symbol"], s["shares"], s["amount"], s["gain"]) for s in sells] == [("VTI", 1.5, 450, -5.5), ("BRK-B", 2, 800, 100), ("GME", 1, 20, 5)]
    assert sells[0]["days"] == ("2026-03-03", "2026-03-02")
    for other in (b"not a zip", b"", xlsx(["a"], head=["Name", "Shares"])):
        assert not gains.is_report(other)
        with pytest.raises(ValueError):
            gains.parse(other)


def test_dropped_in_the_folder_it_fills_in_only_empty_gains(app):
    sell("2026-03-03", "VTI", 450.02, 1.5)
    sell("2026-04-01", "BRK.B", 800, 2, gain=99)          # typed by hand
    sell("2026-03-03", "VTI", 450, 1.5, acct="Second")    # the same sell in another account
    put(app / "1234-2026-rgl.xlsx", REPORT)
    r = autoimport.check_activity()
    assert r["ok"] and "1 sell in Brokerage, 1 already had one" in r["message"]
    assert len(r["warnings"]) == 1 and "GME on May 4, 2026" in r["warnings"][0]
    one, two = account("Brokerage"), account("Second")
    assert saved() == {("VTI", one): -5.5, ("BRK.B", one): 99, ("VTI", two): None}
    assert autoimport.check_activity() is None
    # a sell that comes later gets its gain from the report that was read already
    (app / "activity.csv").write_text("date,account,last_4,type,symbol,shares,amount\n2026-05-04,,1234,sell,GME,1,20\n")
    assert "1 new" in autoimport.check_activity()["message"] and saved()[("GME", one)] == 5
    last = activity.last_import()
    activity.undo_import(last["added_batch"])
    assert saved()[("GME", one)] is None and saved()[("VTI", one)] == -5.5
    assert autoimport.check_activity() is None


def test_an_undone_report_stays_undone(app):
    sell("2026-03-03", "VTI", 450, 1.5)
    put(app / "1234.xlsx", REPORT)
    autoimport.check_activity()
    activity.undo_import(activity.last_import()["added_batch"])
    (app / "activity.csv").write_text("date,account,last_4,type,symbol,shares,amount\n2026-05-04,,1234,sell,GME,1,20\n")
    autoimport.check_activity()
    assert set(saved().values()) == {None}


def test_it_asks_for_the_account_when_the_name_doesnt_say(app):
    sell("2026-03-03", "VTI", 450, 1.5)
    f = app / "gains 2026.xlsx"
    put(f, REPORT)
    r = autoimport.check_activity()
    assert not r["ok"] and "not the account" in r["message"] and saved() == {("VTI", account("Brokerage")): None}
    assert autoimport.check_activity() is None             # said once
    assert autoimport.reports_without_account(autoimport.settings()) == [f]
    assert autoimport.import_report_for(f, account("Brokerage"))["added"] == 1
    assert autoimport.reports_without_account(autoimport.settings()) == [] and saved() == {("VTI", account("Brokerage")): -5.5}


def test_the_account_in_the_files_name(app):
    sells = gains.parse(REPORT)
    db.add_account("Year", "2026", "taxable")
    for name, who in (("1234-2026-rgl.xlsx", "Brokerage"), ("2026 5678.xlsx", "Second"), ("2026-2026.xlsx", "Year"),
                      ("2026.xlsx", None), ("9999-2026.xlsx", None), ("1234 5678.xlsx", None), ("report.xlsx", None)):
        assert gains.account_for(name, name, sells) == (account(who) if who else None), name


def test_what_counts_as_the_same_sell(app):
    sell("2026-03-09", "VTI", 450, 1.5)    # 6 days after
    sell("2026-04-02", "BRK.B", 800, 1)    # other shares
    sell("2026-05-04", "GME", 30, 1)       # other amount
    m = gains.match(gains.parse(REPORT), account("Brokerage"))
    assert m["gains"] == [] and [s["symbol"] for s in m["left"]] == ["VTI", "BRK-B", "GME"]


def test_a_report_doesnt_change_how_later_deposits_count(app):
    sell("2026-03-03", "VTI", 450, 1.5)
    put(app / "1234.xlsx", REPORT)
    autoimport.check_activity()
    with db.connect() as c:
        assert c.execute("SELECT COUNT(*) AS n FROM activity_imports WHERE read = 1").fetchone()["n"] == 0

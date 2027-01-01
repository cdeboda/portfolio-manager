"""Activity (deposits, withdrawals, transfers, dividends, interest) and the graph without money moved in or out."""
import json
import os
import re
from datetime import date, timedelta

import pandas as pd
import pytest

from core import activity, autoimport, db, summary
from core.rebalance import GAIN_NOTE, term_note

TODAY = f"{date.today():%Y-%m-%d}"


@pytest.fixture
def app(tmp_path, monkeypatch):
    """A database with the example accounts (1 Brokerage, 2 Roth IRA, 3 Savings 9012), set up on 2026-01-01."""
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "data" / "portfolio.db"))
    db.init_db()
    db.set_setting("activity_since", "2026-01-01")
    return tmp_path / "data"


def history(rows):
    """[(day, account, value)] as value_history rows"""
    return pd.DataFrame([dict(day=d, account_id=a, name="", invested=v, cash=0.0) for d, a, v in rows])


def updates(*rows):
    with db.connect() as c:
        c.executemany("INSERT INTO account_updates VALUES (?, ?)", rows)


def line(rows, account_id=None, rng="All", today=None):
    s = activity.series_without_flows(history(rows), activity.entries(), rng, today=today, account_id=account_id)
    return [round(x, 2) for x in s["total"]], round(summary.chained(s["ret"]) * 100, 2)


def test_a_deposit_and_a_withdrawal_are_left_out(app):
    updates((1, "2026-01-02"), (1, "2026-01-04"))
    activity.add("2026-01-02", 1, "deposit", 1000)
    activity.add("2026-01-04", 1, "withdrawal", 500)
    activity.add("2026-01-03", 1, "dividend", 20, "VTI")   # earnings stay in
    rows = [("2026-01-01", 1, 1000), ("2026-01-02", 1, 2100), ("2026-01-03", 1, 2310), ("2026-01-04", 1, 1810)]
    # +100 on 2,000 (5%), +210 on 2,100 (10%), 0 -> 1.05 * 1.10 = 15.5%
    assert line(rows) == ([1500, 1600, 1810, 1810], 15.5)  # ends at the real value
    # a range that starts after the deposit doesn't have it
    assert line(rows, rng="1W", today=pd.Timestamp("2026-01-10")) == ([1810, 1810], 0)


def test_with_no_activity_both_views_are_the_same(app):
    rows = [("2026-01-01", 1, 1000), ("2026-01-01", 2, 50), ("2026-01-05", 1, 990), ("2026-01-05", 2, 60), ("2026-01-06", 1, 1200), ("2026-01-06", 2, 70)]
    h = history(rows)
    a, b = summary.total_series(h), activity.series_without_flows(h, activity.entries())
    assert list(a["total"]) == list(b["total"]) and list(a["day"]) == list(b["day"])
    ta, tb = summary.hover_lines(a), summary.hover_lines(b)
    assert list(ta["prev"]) == list(tb["prev"]) and list(ta["since"]) == list(tb["since"])


def test_a_transfer_cancels_out_in_all_accounts(app):
    updates((1, "2026-01-02"), (2, "2026-01-02"))
    activity.add("2026-01-02", 1, "transfer_out", 300)
    activity.add("2026-01-02", 2, "transfer_in", 300)
    rows = [("2026-01-01", 1, 1000), ("2026-01-01", 2, 1000), ("2026-01-02", 1, 710), ("2026-01-02", 2, 1300)]
    assert line(rows)[0] == [2000, 2010]
    assert line(rows, 1)[0] == [700, 710] and line(rows, 2)[0] == [1300, 1300]


def test_a_new_or_deleted_account_is_money_moved_not_a_gain(app):
    activity.add("2026-01-02", 2, "deposit", 500)  # already in the account's first value
    updates((2, "2026-01-02"))
    rows = [("2026-01-01", 1, 1000), ("2026-01-02", 1, 1000), ("2026-01-02", 2, 500), ("2026-01-03", 1, 1000), ("2026-01-03", 2, 550), ("2026-01-04", 1, 1000)]
    assert line(rows)[0] == [950, 950, 1000, 1000]


def test_a_late_deposit_counts_from_the_update_that_shows_it(app):
    activity.add("2026-01-02", 1, "deposit", 1000)
    assert activity.entries().loc[0, "counts"] is None  # waiting
    rows = [("2026-01-01", 1, 1000), ("2026-01-02", 1, 1000), ("2026-01-05", 1, 2000)]
    assert line(rows)[0] == [1000, 1000, 2000]
    updates((1, "2026-01-04"))  # the app wasn't open that day: it shows on the next saved one
    assert activity.entries().loc[0, "counts"] == "2026-01-04" and line(rows)[0] == [2000, 2000, 2000]
    before = activity.entries()[activity.COLUMNS]
    activity.save(before, before.assign(counts_day="2026-01-02"))  # chosen by hand
    assert activity.entries().loc[0, "counts"] == "2026-01-02" and line(rows)[0] == [2000, 1000, 2000]


def test_entries_from_before_updates_were_recorded_dont_wait():
    e = dict(type="deposit", day="2026-01-05", counts_day=None, seen=None)
    assert activity.counts_from(e, [], "2026-02-01") == "2026-01-05"
    assert activity.counts_from(e, ["2026-02-03"], "2026-02-01") == "2026-01-05"
    assert activity.counts_from(e, ["2026-01-07", "2026-02-03"], "2026-02-01") == "2026-01-07"
    assert activity.counts_from({**e, "day": "2026-02-02"}, ["2026-01-07"], "2026-02-01") is None
    assert activity.counts_from({**e, "day": "2026-02-02", "seen": "2026-02-04"}, ["2026-02-02", "2026-02-04"], "2026-02-01") == "2026-02-04"


def test_updates_are_noted_by_imports_and_edits_but_not_by_prices(app):
    def days():
        with db.connect() as c:
            out = [tuple(r) for r in c.execute("SELECT account_id, day FROM account_updates ORDER BY account_id")]
            c.execute("DELETE FROM account_updates")
        return out
    h = pd.DataFrame([dict(symbol="VTI", shares=1, price=100, avg_cost=90)])
    db.replace_holdings(1, h)
    db.replace_holdings(1, h)
    db.upsert_holdings(2, h)
    assert days() == [(1, TODAY), (2, TODAY)]
    db.upsert_holdings(2, h)
    assert days() == [(2, TODAY)]
    db.update_prices({"VTI": 105})
    db.save_accounts(db.accounts_df())
    assert days() == []
    activity.add(TODAY, 1, "deposit", 50, move_cash=True)
    assert days() == [(1, TODAY)] and float(db.accounts_df().set_index("id").loc[1, "cash"]) == 50
    with pytest.raises(ValueError):
        activity.add(TODAY, 1, "withdrawal", 60, move_cash=True)
    assert len(activity.entries()) == 1


def test_reading_an_activity_file():
    df, warns = activity.parse(
        "Date,Account,Last 4,Type,Symbol,Amount,Note\n"
        "2026-01-05,Brokerage,,Deposit,,\"$1,500.00\",\n"
        "1/6/2026,Brokerage,1234,withdrawal,,(100),rent\n"
        "2026-01-07,,1234,Transfer Out,,-25,\n"
        "2026-01-08,Roth IRA,,dividend,vti,12.4,\n"
        "2026-01-09,Roth IRA,,interest,,-1.10,margin\n"
        "2026-01-10,Roth IRA,,deposit,,-5,\n"
        "2026-01-10,Roth IRA,,gift,VTI,5,\n"
        "2026-13-45,Roth IRA,,deposit,,5,\n"
        "2999-01-01,Roth IRA,,deposit,,5,\n"
        "2026-01-10,,,deposit,,5,\n"
        "2026-01-10,Roth IRA,,deposit,,abc,\n")
    assert list(zip(df["day"], df["type"], df["amount"])) == [
        ("2026-01-05", "deposit", 1500.0), ("2026-01-06", "withdrawal", 100.0), ("2026-01-07", "transfer_out", 25.0),
        ("2026-01-08", "dividend", 12.4), ("2026-01-09", "interest", -1.1)]
    assert df.loc[3, "symbol"] == "VTI" and df.loc[2, "last_4"] == "1234" and len(warns) == 6
    assert len(activity.parse(activity.TEMPLATE)[0]) == 9 and not activity.parse(activity.TEMPLATE)[1]
    for text in ("", "date,type\n", "date,type,amount\n"):
        with pytest.raises(ValueError):
            activity.parse(text)


HEAD = "date,account,last_4,type,symbol,amount,note,id\n"


def write(path, text, later=0):
    path.parent.mkdir(exist_ok=True)
    path.write_text(HEAD + text)
    t = path.stat().st_mtime + later
    os.utime(path, (t, t))


def amounts():
    return sorted(activity.entries()["amount"])


def test_overlapping_files_add_only_what_is_new(app):
    f = app / "imports" / "activity.csv"
    write(f, "2026-01-05,Brokerage,,deposit,,100,first,\n2026-01-06,Brokerage,,dividend,VTI,5,,\n2026-01-06,Brokerage,,dividend,VTI,5,,\n")
    r = autoimport.check_activity()
    assert r["ok"] and "3 new" in r["message"] and amounts() == [5, 5, 100]  # two equal rows in one file are two entries
    assert autoimport.check_activity() is None
    write(f, "2026-01-05,Brokerage,,deposit,,100,worded differently,\n2026-01-06,Brokerage,,dividend,VTI,5,,\n"
             "2026-01-06,Brokerage,,dividend,VTI,5,,\n2026-01-07,Brokerage,,interest,,1,,\n", later=10)
    assert "1 new activity entry, 3 already here" in autoimport.check_activity()["message"] and amounts() == [1, 5, 5, 100]
    # deleting or editing an imported entry sticks when the file is read again
    df = activity.entries()[activity.COLUMNS]
    after = df[df["amount"] != 1].copy()
    after.loc[after["amount"] == 100, "amount"] = 120
    assert activity.save(df, after) == "Activity: 1 changed, 1 deleted."
    assert "no new activity" in autoimport.check_activity(force=True)["message"] and amounts() == [5, 5, 120]
    # one typed in by hand isn't added again by a file
    activity.add("2026-01-08", 1, "deposit", 42)
    write(app / "imports" / "more activity.csv", "2026-01-08,Brokerage,,deposit,,42,,\n2026-01-09,Brokerage,,deposit,,7,,\n", later=20)
    autoimport.check_activity()
    assert amounts() == [5, 5, 7, 42, 120]
    last = activity.last_import()
    assert last["added"] == 1 and activity.undo_import(last["added_batch"]) == 1 and amounts() == [5, 5, 42, 120]
    assert autoimport.check_activity() is None  # not read again by itself
    assert autoimport.check_activity(force=True)["ok"] and 7 in amounts()


def test_the_brokers_id_decides_when_there_is_one(app):
    f = app / "activity.csv"  # right in the data folder works too
    write(f, "2026-01-05,Brokerage,,deposit,,100,,a1\n2026-01-05,Brokerage,,deposit,,100,,a2\n2026-01-05,Brokerage,,deposit,,100,,a2\n")
    autoimport.check_activity()
    assert amounts() == [100, 100]
    write(f, "2026-01-06,Brokerage,,deposit,,100,,a1\n2026-01-05,Brokerage,,deposit,,100,,a3\n", later=10)  # a1's date was corrected
    autoimport.check_activity()
    assert amounts() == [100, 100, 100]


def test_an_entry_missing_from_an_earlier_import_counts_from_the_later_one(app):
    yesterday = f"{date.today() - timedelta(days=1):%Y-%m-%d}"
    updates((1, yesterday), (1, TODAY))
    with db.connect() as c:
        c.execute("INSERT INTO activity_imports(batch, day, file, mtime) VALUES ('old', ?, 'x', 0)", (yesterday,))
    write(app / "imports" / "activity.csv", f"{yesterday},Brokerage,,deposit,,100,,\n")
    autoimport.check_activity()
    assert activity.entries().loc[0, "counts"] == TODAY


def test_a_file_with_an_unknown_account_is_read_again_once_it_exists(app):
    write(app / "imports" / "activity.csv", "2026-01-05,Joint,4444,deposit,,100,,\n2026-01-05,Brokerage,,deposit,,50,,\n")
    r = autoimport.check_activity()
    assert not r["ok"] and "Joint 4444" in r["message"] and amounts() == [50]
    assert autoimport.check_activity() is None
    db.add_account("Joint", "4444")
    assert autoimport.check_activity()["ok"] and amounts() == [50, 100]


def test_both_files_import_together_and_never_as_each_other(app):
    (app / "imports").mkdir()
    (app / "imports" / "holdings.csv").write_text("symbol,quantity,price,account\nVTI,3,300,Brokerage\n")
    write(app / "imports" / "holdings activity.csv", "2026-01-05,Brokerage,,dividend,VTI,9,,\n", later=30)  # newer, and matches both names
    r = autoimport.check_all()
    assert r["ok"] and "1 holding for" in r["message"] and "1 new activity" in r["message"]
    assert list(db.holdings_df()["symbol"]) == ["VTI"] and activity.dividends(1) == {"VTI": 9.0}
    from core.importer import parse_holdings_csv
    with pytest.raises(ValueError, match="activity file"):
        parse_holdings_csv(activity.TEMPLATE)
    (app / "imports" / "activity bad.csv").write_text("nothing,useful\n1,2\n")
    r = autoimport.check_activity()
    assert not r["ok"] and "Couldn't read" in r["message"] and autoimport.check_activity() is None


def test_moving_holdings_to_the_imports_folder_doesnt_import_again(app):
    f = app / "holdings.csv"
    f.write_text("symbol,quantity,price,account\nVTI,3,300,Brokerage\n")
    assert autoimport.check()["ok"]
    f.rename(app / "imports" / "holdings.csv")
    assert autoimport.check() is None


def test_a_holdings_file_in_use_is_tried_again(app, monkeypatch):
    (app / "holdings.csv").write_text("symbol,quantity,price,account\nVTI,3,300,Brokerage\n")
    with monkeypatch.context() as m:
        def locked(self):
            raise PermissionError(13, "in use")
        m.setattr("pathlib.Path.read_bytes", locked)
        assert autoimport.check() is None
        assert "can't be opened right now" in autoimport.check(force=True)["message"]
        (app / "activity.csv").write_text("date,account,type,amount\n2026-01-05,Brokerage,deposit,5\n")
        assert "can't be opened right now" in autoimport.check_activity(force=True)["message"]
    assert autoimport.check()["ok"] and autoimport.check_activity()["ok"] and autoimport.check_all() is None


def test_a_restore_isnt_undone_by_the_import_folder(app):
    (app / "holdings.csv").write_text("symbol,quantity,price,account\nVTI,3,300,Brokerage\n")
    db.replace_holdings(1, pd.DataFrame([dict(symbol="BND", shares=1, price=70.0, avg_cost=None)]))
    backup = db.backup_bytes()
    (app / "activity.csv").write_text("date,account,type,amount\n2026-01-05,Brokerage,deposit,5\n")
    assert autoimport.check_all()["ok"] and len(activity.entries()) == 1
    assert not autoimport.leave_current_files()
    db.restore_from_bytes(backup)
    assert autoimport.leave_current_files() and autoimport.check_all() is None
    assert list(db.holdings_df()["symbol"]) == ["BND"] and activity.entries().empty and not activity.last_import()["summary"]
    assert autoimport.check(force=True)["ok"] and autoimport.check_activity(force=True)["ok"]  # Import now
    assert list(db.holdings_df()["symbol"]) == ["VTI"] and len(activity.entries()) == 1


def test_an_older_backup_restores(app, tmp_path):
    with db.connect() as c:  # as made by a version without activity
        for t in ("updated_cash", "updated_holding", "added_holding", "deleted_holding"):
            c.execute(f"DROP TRIGGER {t}")
        for t in ("activity", "activity_imports", "account_updates"):
            c.execute(f"DROP TABLE {t}")
        c.execute("DELETE FROM settings WHERE key = 'activity_since'")
        for d, cash in (("2026-01-01", 0), ("2026-01-02", 0), ("2026-01-03", 500)):
            c.execute("INSERT INTO value_history VALUES (?, 1, 'Brokerage', 100, ?)", (d, cash))
    old = db.backup_bytes()
    db.init_db()
    activity.add("2026-01-02", 1, "deposit", 500)
    assert activity.entries().loc[0, "counts"] == "2026-01-03"  # the past change in cash was noted
    db.restore_from_bytes(old)
    assert activity.entries().empty and db.get_setting("activity_since") == TODAY


def test_the_tabs_show_activity(app):
    from pathlib import Path
    from conftest import latest_day
    from streamlit.testing.v1 import AppTest
    db.set_setting("use_internet", "0")
    db.replace_holdings(1, pd.DataFrame([dict(symbol="VTI", shares=10, price=110, avg_cost=100)]))
    activity.add(TODAY, 1, "dividend", 25, "VTI")
    activity.add(TODAY, 1, "deposit", 300)
    with db.connect() as c:
        c.execute("INSERT INTO value_history VALUES (?, 1, 'Brokerage', 700, 0)", (f"{date.today() - timedelta(days=1):%Y-%m-%d}",))
    main = str(Path(__file__).resolve().parent.parent / "app" / "main.py")
    at = AppTest.from_file(main, default_timeout=60).run()
    assert not at.exception
    text = " ".join(m.value for m in at.markdown)
    assert "Deposits" in text and "$300.00" in text and "\\$125.00 (+12.5%)" in text
    assert latest_day(at)["since"] == "+$400.00 (+57.1%)"
    at.toggle(key="cfg_chart_flows").set_value(False).run()
    assert not at.exception and db.get_setting("chart_flows") == "0"
    assert latest_day(at)["since"] == "+$100.00 (+10.0%)"  # 700 -> 1,100, of which 300 was added


@pytest.mark.parametrize("text", [
    'Activity Date,Process Date,Settle Date,Instrument,Description,Trans Code,Quantity,Price,Amount\n12/22/2026,12/22/2026,12/23/2026,VTI,Fund,Buy,2,$300,($600.00)\n',
    'Transactions for account ...4321\nDate,Action,Symbol,Description,Quantity,Price,Fees & Comm,Amount\n12/22/2026,Buy,VTI,Fund,2,$300,,-$600.00\n',
    'Run Date,Account,Account Number,Action,Symbol,Description,Type,Quantity,Price ($),Amount ($),Settlement Date\n12/22/2026,Individual,X00004321,YOU BOUGHT,VTI,Fund,Cash,2,300,-600,12/23/2026\n',
    'date,type,symbol,quantity,price,amount\n2026-12-22,sell,VTI,2,300,600\n',
])
def test_a_brokers_transactions_are_not_holdings(app, text):
    from core.importer import parse_holdings_csv
    with pytest.raises(ValueError, match="list of transactions"):
        parse_holdings_csv(text)
    (app / "holdings.csv").write_text(text)
    db.replace_holdings(1, pd.DataFrame([dict(symbol="BND", shares=5, price=70, avg_cost=70)]))
    assert not autoimport.check()["ok"] and list(db.holdings_df()["symbol"]) == ["BND"]


def test_a_brokers_transactions_are_not_read_as_activity():
    with pytest.raises(ValueError, match="broker's own transaction file"):
        activity.parse("Activity Date,Instrument,Trans Code,Quantity,Price,Amount\n12/22/2026,VTI,Buy,2,$300,($600.00)\n")


def test_holdings_with_a_date_or_a_type_still_import():
    from core.importer import parse_holdings_csv
    for text in ("Account Number,Symbol,Quantity,Last Price,Type\nX00004321,VTI,2,300,Cash\n",
                 "Date,Type,Symbol,Quantity,Price\n2026-12-22,ETF,VTI,2,300\n",
                 "Symbol,Quantity,Price,Purchase Date\nVTI,2,300,2020-01-05\n"):
        df, _ = parse_holdings_csv(text)
        assert list(df["symbol"]) == ["VTI"] and list(df["shares"]) == [2]


def count_day(day):
    return activity.entries().set_index("day").loc[day, "counts"]


def test_older_history_in_a_later_file_counts_from_its_own_date(app):
    db.set_setting("activity_since", TODAY)
    updates((1, TODAY))
    ago = lambda n: f"{date.today() - timedelta(days=n):%Y-%m-%d}"  # noqa: E731
    f = app / "imports" / "activity.csv"
    write(f, f"{ago(1)},Brokerage,,dividend,VTI,3,,\n")
    autoimport.check_activity()
    write(f, f"2025-03-01,Brokerage,,deposit,,9000,,\n{ago(4)},Brokerage,,deposit,,50,,\n", later=10)
    autoimport.check_activity()
    assert count_day("2025-03-01") == "2025-03-01"
    assert count_day(ago(4)) == TODAY  # recent: it was still on its way when the first file was made
    s = activity.series_without_flows(history([(ago(2), 1, 50000), (ago(1), 1, 50100), (TODAY, 1, 50250)]), activity.entries())
    assert [round(x) for x in s["total"]] == [50050, 50150, 50250]
    activity.add("2026-01-05", 1, "deposit", 70, move_cash=True)  # an old date, but the cash was added today
    assert count_day("2026-01-05") == TODAY


def test_a_deposit_whose_date_moved_is_asked_about(app):
    f = app / "imports" / "activity.csv"
    activity.add("2026-01-05", 1, "deposit", 2000)
    write(f, "2026-01-08,Brokerage,,deposit,,2000,,\n2026-01-08,Brokerage,,dividend,VTI,5,,\n")
    r = autoimport.check_activity()
    assert not r["ok"] and "1 may repeat" in r["message"] and amounts() == [5, 2000]
    ask, = activity.repeats()
    assert ask["day"] == "2026-01-08" and ask["like"]["day"] == "2026-01-05"
    autoimport.check_activity(force=True)
    assert len(activity.repeats()) == 1  # reading it again doesn't ask twice
    activity.answer_repeats([ask["id"]], same=True)
    assert not activity.repeats() and "no new activity" in autoimport.check_activity(force=True)["message"] and amounts() == [5, 2000]
    # another one, that is new money
    write(f, "2026-01-09,Brokerage,,deposit,,2000,,\n", later=10)
    autoimport.check_activity()
    activity.answer_repeats([activity.repeats()[0]["id"]], same=False)
    assert amounts() == [5, 2000, 2000]
    assert activity.undo_import(activity.last_import()["added_batch"]) == 1 and amounts() == [5, 2000]


@pytest.mark.parametrize("saved, file", [
    ("2026-01-05,Brokerage,,deposit,,100,,\n", "2026-01-05,Brokerage,,deposit,,100,,\n2026-01-07,Brokerage,,deposit,,100,,\n"),  # both are listed
    ("2026-01-05,Brokerage,,deposit,,100,,\n", "2026-01-16,Brokerage,,deposit,,100,,\n"),      # 6 days
    ("2026-01-05,Brokerage,,deposit,,100,,\n", "2026-01-06,Brokerage,,withdrawal,,100,,\n"),
    ("2026-01-05,Brokerage,,deposit,,100,,\n", "2026-01-06,Roth IRA,,deposit,,100,,\n"),
    ("2026-01-05,Brokerage,,deposit,,100,,a1\n", "2026-01-06,Brokerage,,deposit,,100,,a2\n"),  # the broker says they're two
    ("2026-01-05,Brokerage,,dividend,VTI,5,,\n", "2026-01-06,Brokerage,,dividend,BND,5,,\n"),     # another ticker
    ("2026-01-05,Brokerage,,dividend,VTI,5,,\n", "2026-01-11,Brokerage,,dividend,VTI,5,,\n"),     # weekly ones are their own
    ("2026-01-05,Brokerage,,fee,,5,,\n", "2026-01-06,Brokerage,,fee,,6,,\n"),
])
def test_what_is_not_asked_about(app, saved, file):
    f = app / "imports" / "activity.csv"
    write(f, saved)
    autoimport.check_activity()
    write(f, file, later=10)
    assert autoimport.check_activity()["ok"] and not activity.repeats() and len(activity.entries()) == 2


def test_an_account_missing_from_the_holdings_file_is_mentioned(app):
    f = app / "holdings.csv"
    head = "symbol,quantity,price,account\n"
    both = head + "VTI,3,300,Brokerage\nBND,2,70,Roth IRA\n"
    def read(text, later):
        f.write_text(text)
        t = f.stat().st_mtime + later
        os.utime(f, (t, t))
        return autoimport.check()
    assert not read(both, 0)["warnings"]
    r = read(head + "VTI,4,300,Brokerage\n", 10)
    assert r["ok"] and len(r["warnings"]) == 1 and "Roth IRA was in holdings.csv last time" in r["warnings"][0]
    assert not read(head + "VTI,5,300,Brokerage\n", 20)["warnings"]  # said once
    assert not read(both, 30)["warnings"] and len(db.holdings_df()) == 2


def test_the_activity_filters_dont_touch_hidden_entries(app):
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    db.set_setting("use_internet", "0")
    activity.add("2025-05-01", 1, "deposit", 111)
    activity.add(TODAY, 1, "dividend", 7, "VTI")
    activity.add("2026-01-05", 1, "deposit", 2000)
    write(app / "imports" / "activity.csv", "2026-01-08,Brokerage,,deposit,,2000,,\n")
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app" / "main.py"), default_timeout=60).run()
    assert not at.exception and any("Is it the same money?" in m.value for m in at.markdown)
    diff, = [m.value for m in at.markdown if "| Yours | File |" in m.value]
    assert "| Date | Jan 5, 2026 | Jan 8, 2026 |" in diff and "Amount" not in diff  # only what's different
    at.selectbox(key="act_type_pick").set_value("deposit").run()
    at.selectbox(key="act_year_pick").set_value(2025).run()
    assert not at.exception and any("2025: Deposits" in m.value and "$111.00" in m.value for m in at.markdown)
    ask, = activity.repeats()
    at.button(key=f"rep_same_{ask['id']}").click().run()
    assert not at.exception and not activity.repeats() and amounts() == [7, 111, 2000]
    write(app / "imports" / "activity2.csv", "2026-01-20,Brokerage,,deposit,,300,,\n")
    autoimport.check_activity(force=True)
    at.selectbox(key="act_year_pick").set_value("All years").run()
    at.selectbox(key="act_type_pick").set_value("typed").run()
    assert not at.exception and [7, 2000, 111] in [d.value["amount"].tolist() for d in at.dataframe if "amount" in d.value]
    assert amounts() == [7, 111, 300, 2000]


def values(*rows):
    with db.connect() as c:
        c.executemany("INSERT INTO value_history VALUES (?, 1, 'Brokerage', ?, 0)", rows)


def test_a_deposit_from_before_updates_were_recorded_counts_when_the_value_shows_it(app):
    db.set_setting("activity_since", "2026-01-10")
    updates((1, "2026-01-10"))
    values(("2026-01-05", 10000), ("2026-01-06", 10020), ("2026-01-07", 10010), ("2026-01-10", 12030), ("2026-01-12", 12000))
    activity.add("2026-01-06", 1, "deposit", 1500)
    activity.add("2026-01-06", 1, "deposit", 500)   # both came together
    assert set(activity.entries()["counts"]) == {"2026-01-10"}
    rows = [("2026-01-05", 1, 10000), ("2026-01-06", 1, 10020), ("2026-01-07", 1, 10010), ("2026-01-10", 1, 12030), ("2026-01-12", 1, 12000)]
    assert line(rows)[0] == [12000, 12020, 12010, 12030, 12000]


def test_a_deposit_the_values_dont_show_keeps_its_own_date(app):
    db.set_setting("activity_since", "2026-01-10")
    values(("2026-01-05", 10000), ("2026-01-07", 10900), ("2026-01-08", 10910), ("2026-01-09", 10890), ("2026-01-12", 11300))
    for day, amount, counts in (("2026-01-06", 900, "2026-01-07"),   # the next day in the graph
                                ("2026-01-08", 5000, "2026-01-08"),  # nothing like it
                                ("2026-01-08", 410, "2026-01-08"),   # Jan 12 fits, but no update was recorded that day
                                ("2026-01-06", 20, "2026-01-06"),    # too small to tell from the market
                                ("2025-12-01", 900, "2025-12-01")):  # before the graph starts
        activity.add(day, 1, "deposit", amount)
        assert activity.entries()["counts"].tolist() == [counts], (day, amount)
        with db.connect() as c:
            c.execute("DELETE FROM activity")


def test_the_launcher_checks_the_port(monkeypatch):
    import socket
    from core import port
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        n = s.getsockname()[1]
        assert port.check(n, wait=0.2, running_after=0.1, pause=0.05) == port.BUSY
        monkeypatch.setattr(port, "answers", lambda p: True)
        assert port.check(n, wait=1, running_after=0.1, pause=0.05) == port.OPEN
        monkeypatch.setattr(port.time, "sleep", lambda t: s.close())  # taken only for a moment, or just quit
        assert port.check(n) == port.FREE


TRADES = "date,account,type,symbol,shares,price,amount,realized_gain,id\n"


def trades(path, text, later=0):
    write(path, "", later)
    path.write_text(TRADES + text)
    t = path.stat().st_mtime + later
    os.utime(path, (t, t))


def test_reading_trades_and_fees():
    df, warns = activity.parse(TRADES + "2026-01-05,Brokerage,Buy,vti,2,300,,,\n"         # amount worked out
                               "2026-01-06,Brokerage,sold,VTI,-1,310,310,(25.50),\n"        # a loss
                               "2026-01-07,Brokerage,sell,VTI,1,310,310,,\n"                # gain not known
                               "2026-01-08,Brokerage,fee,,,,-5,,\n"
                               "2026-01-09,Brokerage,buy,,1,10,10,,\n"                      # no ticker
                               "2026-01-09,Brokerage,buy,VTI,1,,,,\n"                       # no amount
                               "2026-01-10,Brokerage,sell,VTI,1,310,310,900,\n"             # more than it sold for
                               "2026-01-11,Brokerage,deposit,,3,,50,7,\n")                  # shares and gain don't belong here
    got = [(t, a, s, g) for t, a, s, g in zip(df["type"], df["amount"], df["shares"], df["gain"])]
    assert got == [("buy", 600.0, 2.0, None), ("sell", 310.0, 1.0, -25.5), ("sell", 310.0, 1.0, None), ("fee", 5.0, None, None),
                   ("sell", 310.0, 1.0, None), ("deposit", 50.0, None, None)]
    assert len(warns) == 3 and any("Line 8" in w and "900" in w for w in warns)
    assert activity.is_activity(TRADES + "2026-01-05,Brokerage,Buy,vti,2,300,,,\n")
    assert not activity.is_activity("date,type,symbol,shares,amount\n2026-01-05,Stock,VTI,2,600\n")


def test_trades_are_added_once_and_a_gain_can_come_later(app):
    f = app / "imports" / "activity.csv"
    fills = "2026-01-05,Brokerage,sell,VTI,1,100,100,,\n2026-01-05,Brokerage,sell,VTI,1,100,100,,\n2026-01-05,Brokerage,sell,VTI,0.5,200,100,,\n"
    trades(f, fills)
    autoimport.check_activity()
    assert len(activity.entries()) == 3  # two identical fills, and one with the same amount but other shares
    trades(f, fills, later=10)
    autoimport.check_activity()
    assert len(activity.entries()) == 3 and activity.realized(activity.entries(), 2026) == (None, 3)
    trades(f, fills.replace("100,,\n", "100,7,\n", 1).replace("200,100,,", "200,100,-3,"), later=20)
    r = autoimport.check_activity(force=True)
    e = activity.entries()
    assert "realized gain to 2 sells" in r["message"] and len(e) == 3 and activity.realized(e, 2026) == (4.0, 1)
    assert e.set_index("shares").loc[0.5, "gain"] == -3
    # edited by hand, then read again
    before = e[activity.COLUMNS]
    after = before.copy()
    after.loc[after["shares"] == 0.5, "gain"] = 9.0
    assert activity.save(before, after) == "Activity: 1 changed."
    trades(f, fills.replace("200,100,,", "200,100,-3,"), later=30)
    autoimport.check_activity(force=True)
    assert len(activity.entries()) == 3 and activity.realized(activity.entries(), 2026)[0] == 16.0


def test_trades_and_fees_dont_change_the_graph(app):
    updates((1, "2026-01-02"))
    rows = [("2026-01-01", 1, 1000), ("2026-01-02", 1, 995), ("2026-01-03", 1, 1095)]
    activity.add("2026-01-02", 1, "fee", 5)
    activity.add("2026-01-02", 1, "buy", 400, "VTI", shares=4)
    activity.add("2026-01-03", 1, "sell", 300, "VTI", shares=3, gain=20)
    assert line(rows)[0] == [1000, 995, 1095]
    assert set(activity.entries()["counts"]) == {"2026-01-02", "2026-01-03"}
    with pytest.raises(ValueError, match="only a record"):
        activity.add("2026-01-03", 1, "sell", 300, "VTI", move_cash=True)
    row = dict(day="2026-01-03", account_id=1, type="sell", amount=300, symbol="VTI", shares=3, gain=20)
    assert activity.problem(pd.DataFrame([row])) is None
    for bad in (dict(symbol=None), dict(gain=301), dict(type="buy"), dict(shares=-1), dict(amount=-3)):
        assert activity.problem(pd.DataFrame([{**row, **bad}])), bad


def test_sold_shares_count_in_total_return(app):
    # Paid 100 a share for 10. Sold 4 at 130: 520, a gain of 120. 6 left at 150: a gain of 300. 420 on 1,000 is 42%.
    db.replace_holdings(1, pd.DataFrame([dict(symbol="AAA", shares=6, price=150, avg_cost=100), dict(symbol="BBB", shares=1, price=50, avg_cost=100)]))
    activity.add("2026-01-05", 1, "sell", 520, "AAA", shares=4, gain=120)
    activity.add("2026-01-06", 1, "sell", 80, "GONE", shares=1, gain=-20)      # sold completely: paid 100
    activity.add("2026-01-06", 1, "dividend", 5, "GONE")
    activity.add("2026-01-07", 1, "sell", 10, "BBB", shares=0.2)               # gain not known: not counted
    activity.add("2026-01-07", 1, "sell", 999, "OLD", shares=1)
    h, sold = db.holdings_df(1), activity.sold(1)
    r = summary.total_return(h, {}, sold).set_index(h["symbol"])
    assert list(r["gain_text"]) == ["+$420.00", "\u2212$50.00"] and list(r["pct_text"]) == ["+42.0%", "\u221250.0%"]
    a = summary.account_return(h, activity.dividends(1), sold)
    # 420 - 50 - 20 + 5 = 355, on 1,000 + 100 + 100
    assert a["text"] == "+$355.00 (+29.6%)" and a["realized"] == 100 and a["dividends"] == 5
    assert a["closed"] == ["GONE"] and a["unknown"] == ["BBB", "OLD"]


def test_wash_sales_with_trades_already_placed(app):
    from core.rebalance import wash_sales_placed
    today = date(2026, 6, 30)
    activity.add("2026-05-31", 1, "sell", 100, "VTI", shares=1, gain=-10)   # 30 days ago
    activity.add("2026-05-30", 1, "sell", 100, "BND", shares=1, gain=-10)   # 31
    activity.add("2026-06-20", 1, "sell", 100, "QQQ", shares=1, gain=10)    # a gain
    activity.add("2026-06-20", 1, "sell", 100, "NEW", shares=1)             # not known
    activity.add("2026-06-20", 2, "sell", 100, "SCHD", shares=1, gain=-10)  # in a Roth
    activity.add("2026-06-25", 2, "buy", 100, "IWM", shares=1)
    who = {1: ("Taxed", "taxable"), 2: ("Roth", "roth")}
    placed = [{**t, "account": who[t["account_id"]][0], "tax": who[t["account_id"]][1]} for t in activity.recent_trades(30, today)]
    assert "BND" not in {t["symbol"] for t in placed} and len(placed) == 5
    plan = lambda *rows: pd.DataFrame([{"Action": a, "Symbol": s, "Est. gain ($)": g} for a, s, g in rows])  # noqa: E731
    buys = plan(*[("BUY", s, None) for s in ("VTI", "BND", "QQQ", "NEW", "SCHD", "IWM")])
    got = wash_sales_placed([("Roth", "roth", buys), ("Taxed", "taxable", plan(("SELL", "IWM", -40.0), ("SELL", "VTI", 5.0)))], placed)
    assert [(w["account"], w["symbol"], w["action"], w["other"], w["loss"], w["roth"], w["day"]) for w in got] == [
        ("Roth", "VTI", "BUY", "Taxed", 10.0, True, "2026-05-31"), ("Roth", "NEW", "BUY", "Taxed", None, True, "2026-06-20"),
        ("Taxed", "IWM", "SELL", "Roth", 40.0, True, "2026-06-25")]
    assert wash_sales_placed([("Roth", "roth", buys)], placed, exempt=lambda s: True) == []


def test_a_1_13_database_gets_the_new_columns(app):
    activity.add("2026-01-05", 1, "deposit", 42, note="kept")
    with db.connect() as c:
        c.execute("ALTER TABLE activity DROP COLUMN shares")
        c.execute("ALTER TABLE activity DROP COLUMN gain")
    old = db.backup_bytes()
    db.init_db()
    activity.add("2026-01-06", 1, "sell", 10, "VTI", shares=1, gain=2)
    assert amounts() == [10, 42]
    db.restore_from_bytes(old)
    assert amounts() == [42] and activity.sold(1) == {} and activity.entries().loc[0, "note"] == "kept"


def test_trades_without_an_amount_column():
    text = "date,account,type,symbol,shares,price\n2026-01-05,Brokerage,buy,VTI,2,300\n2026-01-06,Brokerage,deposit,,,\n"
    df, warns = activity.parse(text)
    assert activity.is_activity(text) and list(df["amount"]) == [600.0] and len(warns) == 1
    assert not activity.is_activity("date,account,symbol,shares,price\n2026-01-05,Brokerage,VTI,2,300\n")


def test_a_trade_with_a_moved_date_asks_first(app):
    f = app / "imports" / "activity.csv"
    base = "2026-01-05,Brokerage,sell,VTI,2,100,200,,\n2026-01-06,Brokerage,buy,BND,1,70,70,,\n"
    trades(f, base + "2026-01-07,Brokerage,buy,BND,1,70,70,,\n")   # two alike in one file: both kept
    autoimport.check_activity()
    assert len(activity.entries()) == 3 and activity.repeats() == []
    # the sell is a day later now; the others differ in ticker, shares, or are 6 days off
    trades(f, base.replace("2026-01-05", "2026-01-06") + "2026-01-07,Brokerage,buy,BND,1,70,70,,\n2026-01-06,Brokerage,sell,QQQ,2,100,200,,\n"
              "2026-01-06,Brokerage,sell,VTI,4,50,200,,\n2026-01-11,Brokerage,sell,VTI,2,100,200,,\n", later=10)
    autoimport.check_activity()
    ask = activity.repeats()
    assert [(r["symbol"], r["shares"], r["day"], r["like"]["day"]) for r in ask] == [("VTI", 2.0, "2026-01-06", "2026-01-05")]
    assert len(activity.entries()) == 6 and activity.realized(activity.entries(), 2026) == (None, 4)  # it doesn't count yet
    activity.answer_repeats([ask[0]["id"]], True)
    f.touch()
    autoimport.check_activity(force=True)
    assert len(activity.entries()) == 6 and activity.repeats() == []
    activity.add("2026-02-01", 1, "buy", 50, "SCHD")               # typed without its shares, then in a file with them
    trades(f, "2026-02-01,Brokerage,buy,SCHD,2,25,50,,\n", later=20)
    autoimport.check_activity()
    assert [r["symbol"] for r in activity.repeats()] == ["SCHD"]


def test_totals_of_every_year(app):
    activity.add("2025-03-01", 1, "sell", 100, "VTI", shares=1, gain=5)
    activity.add("2026-01-01", 1, "sell", 100, "VTI", shares=1, gain=-2)
    activity.add("2026-01-02", 1, "sell", 100, "VTI", shares=1)
    activity.add("2025-03-01", 1, "fee", 5)
    e = activity.entries()
    assert activity.realized(e, None) == (3.0, 1) and activity.realized(e, 2025) == (5.0, 0)
    assert activity.totals(e, None)["fee"] == 5 and activity.totals(e, 2026)["fee"] == 0


def test_the_same_sell_with_a_moved_date_gives_its_gain(app):
    f = app / "imports" / "activity.csv"
    trades(f, "2026-01-05,Brokerage,sell,VTI,2,100,200,,\n2026-01-08,Brokerage,sell,VTI,2,100,200,,\n2026-01-08,Brokerage,sell,BND,1,70,70,9,\n"
              "2026-01-08,Brokerage,buy,QQQ,1,70,70,,\n")
    autoimport.check_activity()
    trades(f, "2026-01-06,Brokerage,sell,VTI,2,100,200,11,\n2026-01-09,Brokerage,sell,VTI,2,100,200,-22,\n2026-01-09,Brokerage,sell,BND,1,70,70,3,\n"
              "2026-01-09,Brokerage,buy,QQQ,1,70,70,,\n", later=10)
    autoimport.check_activity()
    ask = [r["id"] for r in activity.repeats()]
    assert len(ask) == 4 and activity.realized(activity.entries(), None) == (9.0, 2)
    activity.answer_repeats(ask, True)
    e = activity.entries()
    got = {(d, s): g for d, s, g in zip(e["day"], e["symbol"], e["gain"])}
    assert len(e) == 4 and activity.repeats() == []
    assert got[("2026-01-05", "VTI")] == 11 and got[("2026-01-08", "VTI")] == -22
    assert got[("2026-01-08", "BND")] == 9  # one that's there isn't changed
    activity.answer_repeats(ask, False)  # already answered
    assert len(activity.entries()) == 4


def test_same_entries_are_found_and_deleting_one_empties_the_list(app):
    for shares in (1, 1, 2):
        activity.add("2026-01-05", 1, "buy", 50, "VTI", shares=shares)
    activity.add("2026-01-05", 2, "buy", 50, "VTI", shares=1)
    for amount in (0.01, 0.01, 0.02):
        activity.add("2026-01-06", 1, "interest", amount)
    e = activity.entries()
    same = activity.same_entries(e)
    assert list(same["type"]) == ["interest", "interest", "buy", "buy"] and set(same["amount"]) == {0.01, 50}
    acts = same[same["type"] == "buy"]
    activity.save(acts[activity.COLUMNS], acts[activity.COLUMNS].iloc[1:])
    left = activity.entries()
    assert len(left) == len(e) - 1 and list(activity.same_entries(left)["type"]) == ["interest", "interest"]
    assert activity.same_entries(left.iloc[:0]).empty


def test_trades_newer_than_the_holdings(app):
    h = pd.DataFrame([dict(symbol="VTI", shares=10, price=100, avg_cost=90)])
    db.replace_holdings(1, h)
    assert db.holdings_days()[1] == TODAY

    def held(day):
        db.set_setting("holdings_day:1", day)
        return db.holdings_days()

    activity.add("2026-01-05", 1, "buy", 100, "VTI", shares=1)
    activity.add("2026-01-07", 1, "sell", 50, "BND", shares=1)
    activity.add("2026-01-08", 1, "dividend", 5, "VTI")  # not a trade
    activity.add("2026-01-09", 2, "buy", 100, "VTI", shares=1)  # an account never updated has nothing to compare with
    days = {1: held("2026-01-05")[1]}
    assert {k: [(t["type"], t["symbol"]) for t in v] for k, v in activity.newer_trades(days).items()} == {1: [("sell", "BND")]}
    assert len(activity.newer_trades({1: "2026-01-04"})[1]) == 2 and activity.newer_trades({1: "2026-01-07"}) == {} == activity.newer_trades({})

    # a new price, average cost or cash doesn't make the shares newer; an import does, also with the same shares
    db.replace_holdings(1, h.assign(price=120, avg_cost=95))
    activity.add("2026-01-06", 1, "deposit", 10, move_cash=True)
    assert db.holdings_days()[1] == "2026-01-05"
    db.replace_holdings(1, h, fill_missing=True)
    assert db.holdings_days()[1] == TODAY
    held("2026-01-05")
    db.replace_holdings(1, h.assign(shares=11))
    assert db.holdings_days()[1] == TODAY


def test_dividend_income(app):
    for day, kind, amount, sym in (("2024-12-30", "dividend", 10, "VTI"), ("2025-03-05", "dividend", 20, "BND"), ("2025-03-20", "dividend", 5, "VTI"),
                                   ("2025-12-31", "dividend", 40, "VTI"), ("2026-02-01", "dividend", 60, None), ("2026-02-02", "interest", 99, None)):
        activity.add(day, 1, kind, amount, sym)
    e, today = activity.entries(), date(2026, 2, 15)

    def got(by, year=None):
        bars, payers = activity.dividend_income(e, by, year, today)
        return {k: v for k, v in zip(bars["label"], bars["amount"]) if v}, len(bars), dict(zip(payers["symbol"], payers["amount"]))

    # Mar 2025 to Feb 2026 without a year, so Dec 2024 is out
    assert got("Months") == ({"Mar 2025": 25, "Dec 2025": 40, "Feb 2026": 60}, 12, {"No ticker": 60, "VTI": 45, "BND": 20})
    assert got("Months", 2025) == ({"Mar": 25, "Dec": 40}, 12, {"VTI": 45, "BND": 20})
    assert got("Months", 2023) == ({}, 12, {})
    assert got("Years") == ({"2024": 10, "2025": 65, "2026": 60}, 3, {"No ticker": 60, "VTI": 55, "BND": 20})
    assert round(activity.dividend_income(e, "Months", 2025, today)[1]["share"].sum(), 6) == 100
    empty = activity.dividend_income(activity.entries(3), "Years", None, today)
    assert list(empty[0]["label"]) == ["2026"] and empty[1].empty


def test_dividend_hover(app):
    for day, amount, sym in (("2025-03-05", 20, "BND"), ("2025-03-20", 59.8, "VTI"), ("2025-03-21", 0.2, None), ("2025-04-01", 5, "VTI"),
                             ("2025-05-01", 9, "VTI"), ("2025-05-02", -2, "BND")):
        activity.add(day, 1, "dividend", amount, sym)

    def boxes(by, **more):
        bars, _ = activity.dividend_income(activity.entries(), by, 2025 if by == "Months" else None, date(2025, 12, 31))
        expr = activity.dividend_hover(bars, by[:-1], **more)
        return {json.loads(a): json.loads(b) for a, b in re.findall(r"datum\.label === (.+?) \? (\{.*?\}) :", expr)}

    got = boxes("Months")
    assert list(got["Mar"].items()) == [("Month", "Mar"), ("Total", "$80.00"), ("1. VTI", "$59.80 (75%)"), ("2. BND", "$20.00 (25%)"),
                                        ("3. No ticker", "$0.20 (<1%)")]
    assert got["Apr"] == {"Month": "Apr", "Total": "$5.00", "1. VTI": "$5.00 (100%)"}
    assert "%" not in str(got["May"]) and got["May"]["Total"] == "$7.00"  # a correction
    assert set(got) == {"Mar", "Apr", "May"}
    assert boxes("Months", most=2)["Mar"] == {"Month": "Mar", "Total": "$80.00", "1. VTI": "$59.80 (75%)", "Other (2)": "$20.20 (25%)"}
    assert boxes("Years")["2025"]["Total"] == "$92.00"


COINS = "date,account,type,symbol,shares,price,amount,note\n"


def test_coins_moved_in_can_have_a_price_instead_of_an_amount(app):
    df, warns = activity.parse(COINS + "2026-01-05,Brokerage,deposit,ltc,10,80.5,,wallet\n2026-01-06,Brokerage,withdrawal,LTC,-2,80,,\n"
                                       "2026-01-07,Brokerage,deposit,,10,80,,\n2026-01-08,Brokerage,deposit,LTC,10,,,\n"
                                       "2026-01-09,Brokerage,deposit,,,,500,\n")
    assert list(zip(df["type"], df["symbol"], df["shares"], df["amount"])) == [
        ("deposit", "LTC", 10, 805.0), ("withdrawal", "LTC", 2, 160.0), ("deposit", None, None, 500.0)]
    assert len(warns) == 1 and warns[0].startswith("Skipped line 4, 5")  # no ticker, or no price


def _load(text):
    new, unknown, _ = activity.match(activity.parse(COINS + text)[0])
    assert unknown.empty
    activity.save_import(new, "activity.csv", 0.0)
    return new


def test_coins_moved_in_are_the_same_ones_when_their_price_differs(app):
    _load("2026-01-05,Brokerage,deposit,LTC,10,80,,\n")
    assert activity.entries()[["shares", "amount"]].values.tolist() == [[10, 800]]
    assert _load("2026-01-05,Brokerage,deposit,LTC,10,81.2,,\n").empty
    assert len(_load("2026-01-05,Brokerage,deposit,LTC,3,80,,\n")) == 1 and not activity.repeats()
    _load("2026-01-07,Brokerage,deposit,LTC,10,82,,\n")            # the date moved: asks
    assert activity.repeats()[0]["like"]["shares"] == 10


def test_coins_typed_in_before_with_only_an_amount_arent_added_again(app):
    activity.add("2026-01-05", 1, "deposit", 800, "LTC")
    assert _load("2026-01-05,Brokerage,deposit,LTC,10,80,,\n").empty
    activity.add("2026-02-05", 1, "deposit", 500)                  # no ticker, and a rough amount
    _load("2026-02-05,Brokerage,deposit,LTC,6,80,,\n")             # $480
    assert activity.repeats()[0]["like"]["amount"] == 500
    _load("2026-02-05,Brokerage,deposit,LTC,60,80,,\n")
    assert len(activity.repeats()) == 1


def test_a_repeat_can_replace_the_saved_entry(app):
    activity.add("2026-02-05", 1, "deposit", 500, note="mine")
    text = "2026-02-06,Brokerage,deposit,LTC,6,80,,\n"
    _load(text)
    ask, = activity.repeats()
    assert set(ask["changes"]) == {"day", "amount", "symbol", "shares"}  # the note is blank in the file
    activity.replace_repeats([ask["id"]])
    e, = activity.entries().to_dict("records")
    assert (e["day"], e["amount"], e["symbol"], e["shares"], e["note"]) == ("2026-02-06", 480, "LTC", 6, "mine")
    assert _load(text).empty and _load("2026-02-05,Brokerage,deposit,,,,500,\n").empty and not activity.repeats()
    assert len(_load(text + text)) == 1  # a second equal one in the file is another deposit


def test_replacing_two_repeats_keeps_them_apart(app):
    for day in ("2026-02-01", "2026-02-02"):
        activity.add(day, 1, "deposit", 500)
    _load("2026-02-03,Brokerage,deposit,,,,500,a\n2026-02-04,Brokerage,deposit,,,,500,b\n")
    for _ in range(2):  # one by one: the second doesn't overwrite the first
        activity.replace_repeats([activity.repeats()[0]["id"]])
    assert sorted(activity.entries()[["day", "note"]].values.tolist()) == [["2026-02-03", "a"], ["2026-02-04", "b"]]
    assert not activity.repeats()


def test_coins_moved_in_count_as_a_gain_only_after_the_transfer(app):
    updates((1, "2026-01-02"))
    _load("2026-01-02,Brokerage,deposit,LTC,10,80,,\n")            # $800 of coins, worth $850 the day after
    rows = [("2026-01-01", 1, 1000), ("2026-01-02", 1, 1800), ("2026-01-03", 1, 1850)]
    assert line(rows) == ([1800, 1800, 1850], 2.78)


def test_undoing_an_import_puts_back_what_it_replaced(app):
    keep = ["day", "amount", "symbol", "note", "shares", "gain", "file_key", "counts_day"]
    activity.add("2026-02-05", 1, "deposit", 500, note="mine")
    before = activity.entries()[keep].astype(object).where(lambda x: x.notna(), None).to_dict("records")
    _load("2026-02-06,Brokerage,deposit,LTC,6,80,,\n")
    activity.replace_repeats([activity.repeats()[0]["id"]])
    last = activity.last_import()
    assert last["added"] == 1  # so Undo is offered
    activity.undo_import(last["added_batch"])
    assert activity.entries()[keep].astype(object).where(lambda x: x.notna(), None).to_dict("records") == before
    _load("2026-02-06,Brokerage,deposit,LTC,6,80,,\n")
    activity.replace_repeats([activity.repeats()[0]["id"]])
    with db.connect() as c:
        c.execute("UPDATE activity SET amount = 490 WHERE hidden = 0")  # changed by hand since: that stays
    activity.undo_import(activity.last_import()["added_batch"])
    e, = activity.entries().to_dict("records")
    assert (e["day"], e["amount"], e["symbol"]) == ("2026-02-05", 490, None)


def test_a_tiny_coin_amount_can_be_in_scientific_notation(app):
    _load("2026-01-05,Brokerage,deposit,BTC,8.2e-05,90000,,\n")
    assert activity.entries()["shares"].tolist() == [8.2e-05]
    assert activity._parse_amount("1E3") == 1000 and activity._parse_amount("e5") is None and activity._parse_amount("1e") is None


def _import(text):
    from core.importer import parse_holdings_csv, resolve_accounts
    rows, _ = parse_holdings_csv("account,symbol,shares,price\n" + text)
    rows["account_id"], _ = resolve_accounts(rows, db.accounts_df(), None)
    autoimport.apply_import(rows)


def test_money_no_entry_explains_is_asked_about(app):
    _import("Brokerage,SGOV,100,100\nBrokerage,CASH,50,1\n")
    assert not activity.unexplained()                                        # its first holdings
    with db.connect() as c:
        c.execute("DELETE FROM settings WHERE key LIKE 'moved:%'")
    _import("Brokerage,SGOV,103,101\nBrokerage,CASH,50,1\n")                 # 3 more at 101; the price rise doesn't count
    u, = activity.unexplained()
    assert (u["account_id"], u["day"], u["amount"]) == (1, TODAY, 303)
    activity.explain(1, TODAY, "deposit", 303.0)
    assert not activity.unexplained() and activity.entries()[["type", "amount", "counts"]].values.tolist() == [["deposit", 303, TODAY]]


def test_a_recorded_deposit_or_a_trade_isnt_asked_about(app):
    _import("Brokerage,SGOV,100,100\nBrokerage,CASH,1000,1\n")
    activity.add(TODAY, 1, "deposit", 500)
    _import("Brokerage,SGOV,105,100\nBrokerage,CASH,1000,1\n")               # the deposit bought it
    assert not activity.unexplained()
    _import("Brokerage,SGOV,100,100\nBrokerage,VTI,5,300\nBrokerage,CASH,0,1\n")   # sold 5, and spent the cash
    assert not activity.unexplained()
    _import("Brokerage,SGOV,200,50\nBrokerage,VTI,5,300\nBrokerage,CASH,0,1\n")    # a split
    assert not activity.unexplained()


def test_money_taken_out_is_asked_about_and_no_stops_it(app):
    _import("Brokerage,SGOV,100,100\nBrokerage,CASH,1000,1\n")
    _import("Brokerage,SGOV,90,100\nBrokerage,CASH,1000,1\n")
    assert activity.unexplained()[0]["amount"] == -1000
    activity.explain(1, TODAY)
    assert not activity.unexplained() and activity.entries().empty
    with db.connect() as c:
        c.execute("UPDATE accounts SET cash = 600 WHERE id = 1")
    _import("Brokerage,SGOV,95,100\n")                                       # no cash in the file: it can have paid for them
    assert not activity.unexplained()


def test_an_emptied_account_starts_at_its_real_value(app):
    updates((1, "2026-01-02"))
    activity.add("2026-01-02", 1, "transfer_out", 990)
    s = activity.series_without_flows(history([("2026-01-01", 1, 1000), ("2026-01-02", 1, 5), ("2026-01-03", 1, 5)]), activity.entries())
    assert s["total"].round(2).tolist() == [1000, 995, 995] and s.attrs["from_start"]
    assert summary.chained(s["ret"]) == pytest.approx(-0.005)


def test_undo_takes_back_the_gains_an_import_filled_in(app):
    _load("2026-02-01,Brokerage,sell,VTI,1,100,100,\n")
    head = "date,account,type,symbol,shares,amount,realized_gain\n"
    new, _, _ = activity.match(activity.parse(head + "2026-02-01,Brokerage,sell,VTI,1,100,20\n")[0])
    activity.save_import(new, "b.csv", 0.0)
    last = activity.last_import()
    assert activity.entries()["gain"].tolist() == [20] and last["added"] == 1
    activity.undo_import(last["added_batch"])
    assert activity.entries()["gain"].isna().all() and len(activity.entries()) == 1


def test_a_pending_deposit_can_settle_ten_days_later(app):
    activity.add("2026-01-05", 1, "deposit", 500)
    _load("2026-01-15,Brokerage,deposit,,,,500,\n")
    assert len(activity.repeats()) == 1 and activity.TRADE_DAYS == 5


@pytest.mark.parametrize("answer", ["deposit", None])
def test_a_second_import_the_same_day_asks_only_about_its_own_money(app, answer):
    def shares(n):
        _import(f"Brokerage,SGOV,{n},100\nBrokerage,CASH,50,1\n")
        return [u["amount"] for u in activity.unexplained()]
    shares(100)
    activity.add(TODAY, 1, "deposit", 200)
    assert shares(105) == [300]                                              # 200 is recorded
    activity.explain(1, TODAY, answer, 300)
    assert not activity.unexplained() and shares(110) == [500]
    activity.explain(1, TODAY, answer, 500)
    assert shares(100) == [-1000]
    activity.explain(1, TODAY)
    assert shares(102) == [200]


def test_missed_days_are_filled_with_past_prices(app):
    from core import catchup
    today = date(2026, 3, 10)
    db.replace_holdings(1, pd.DataFrame([dict(symbol="VTI", shares=10, price=100.0, avg_cost=None), dict(symbol="BTC", shares=1, price=1000.0, avg_cost=None),
                                         dict(symbol="NVDA", shares=2, price=200.0, avg_cost=None), dict(symbol="PRIV", shares=1, price=7.0, avg_cost=None)]))
    with db.connect() as c:
        c.execute("UPDATE accounts SET cash = 50 WHERE id = 1")
        c.execute("DELETE FROM account_updates")
        c.execute("DELETE FROM value_history")
    db.save_history_day("2026-03-06", [dict(id=1, name="Brokerage", invested=2407, cash=50)])  # a Friday
    past = {"VTI": {"2026-03-06": 101.0, "2026-03-09": 110.0}, "BTC-USD": {f"2026-03-0{d}": 1000.0 + d for d in range(6, 10)},
            "NVDA": {"2026-03-06": 50.0, "2026-03-09": 55.0}}                # split 4 for 1 since
    assert catchup.missed_days(today) == ["2026-03-07", "2026-03-08", "2026-03-09"]
    assert catchup.fill(today, lambda ids, start, end: {}) == 0 and len(catchup.waiting()) == 1       # no internet: it waits

    def yahoo(ids, start, end):  # leaves VTI out of the big request, but has it when asked again; never has PRIV
        return {i: past[i] for i in ids if i in past and (i != "VTI" or len(ids) == 1)}
    db.save_history_day("2026-03-10", [dict(id=1, name="Brokerage", invested=1, cash=50)])
    db.replace_holdings(1, pd.DataFrame([dict(symbol="VTI", shares=99, price=110.0, avg_cost=None)]))  # changed since
    assert [catchup.fill(today, yahoo) for _ in range(3)] == [0, 0, 3] and not catchup.waiting()
    h = db.history_df()
    got = h[h["account_id"] == 1].set_index("day")["invested"].to_dict()
    assert got["2026-03-07"] == 1010 + 1007 + 400 + 7 and got["2026-03-09"] == 1100 + 1009 + 440 + 7
    assert not catchup.missed_days(today)
    updates((1, "2026-03-11"))
    assert not catchup.missed_days(date(2026, 3, 15))                       # changed since the last saved day


# ---------- the day money counts from, when a file says another date or comes late ----------
def _flat_account(rise_ago):
    """Account 1, worth $50,000 for ten days, except for $2,000 that came in `rise_ago` days ago. Updated every day."""
    from datetime import date, timedelta
    ago = lambda n: f"{date.today() - timedelta(days=n):%Y-%m-%d}"  # noqa: E731
    db.set_setting("activity_since", ago(10))
    with db.connect() as c:
        c.execute("DELETE FROM account_updates")
        c.execute("DELETE FROM value_history")
        for n in range(10, -1, -1):
            c.execute("INSERT INTO account_updates VALUES (1, ?)", (ago(n),))
            c.execute("INSERT INTO value_history(day, account_id, invested, cash) VALUES (?, 1, ?, 0)", (ago(n), 52000 if n <= rise_ago else 50000))
    return ago


def _returns():
    s = activity.series_without_flows(db.history_df(), activity.entries())
    return [round(x, 4) for x in s["ret"]]


def _file(name, *rows):
    text = "date,account,type,amount\n" + "".join(f"{d},Brokerage,deposit,{a}\n" for d, a in rows)
    activity.import_data(text.encode(), name, name, 1.0)


@pytest.fixture
def flat_db(tmp_path, monkeypatch):
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "portfolio.db"))
    db.init_db()


@pytest.mark.parametrize("rise, mine, files", [(5, 5, 2), (2, 5, 2), (5, 2, 5), (2, 2, 5)])
def test_replacing_a_deposit_keeps_the_day_the_money_came(flat_db, rise, mine, files):
    ago = _flat_account(rise)
    activity.add(ago(mine), 1, "deposit", 2000)
    _file("a.csv", (ago(files), 2000))
    r, = activity.repeats()
    activity.replace_repeats([r["id"]])
    e, = activity.entries().to_dict("records")
    assert e["day"] == ago(files) and e["counts"] == ago(rise)
    assert not any(_returns())
    shown = activity.entries()[activity.COLUMNS]
    assert activity.problem(shown) is None  # so other entries can still be edited


def test_a_deposit_that_a_later_file_adds_counts_from_when_the_money_came(flat_db):
    ago = _flat_account(5)
    _file("a.csv", (ago(9), 1))
    _file("b.csv", (ago(1), 2))                       # a file that should have had it
    _file("c.csv", (ago(5), 1500), (ago(5), 500))     # two that came together
    assert {a: c for a, c in zip(activity.entries()["amount"], activity.entries()["counts"]) if a > 2} == {1500: ago(5), 500: ago(5)}


def test_money_that_was_still_on_its_way_counts_from_the_import(flat_db):
    ago = _flat_account(0)
    _file("a.csv", (ago(0), 1))
    _file("b.csv", (ago(5), 2000))
    assert dict(zip(activity.entries()["amount"], activity.entries()["counts"]))[2000] == ago(0)


def test_a_second_deposit_isnt_taken_for_the_first(flat_db):
    ago = _flat_account(5)
    activity.add(ago(5), 1, "deposit", 2000)
    assert activity._Arrivals().in_time([dict(account_id=1, type="deposit", amount=2000.0, day=ago(5))]) == set()


def test_rows_that_share_an_id_are_all_added(app):
    text = ("date,account,last_4,type,amount,symbol,id,shares\n2026-06-01,Brokerage,,buy,100,VTI,A1,1\n"
            "2026-06-01,Brokerage,,buy,200,VTI,A1,2\n2026-06-01,Brokerage,,buy,200,VTI,A1,2\n")
    new, _, _ = activity.match(activity.parse(text)[0])
    assert list(new["amount"]) == [100, 200]           # the third is the second again
    activity.import_data(text.encode(), "a.csv", "a.csv", 1.0)
    assert activity.match(activity.parse(text)[0])[0].empty


def test_dates_with_a_time():
    for text in ("1/5/2026 10:00", "1/5/2026, 9:30 AM", "2026-01-05T10:00:00", "01/05/26 9:30", " 2026-01-05 "):
        assert activity._parse_day(text) == "2026-01-05"
    assert activity._parse_day("Jan 5, 2026") is None and activity._parse_day("") is None


def test_an_import_that_fails_changes_nothing_and_is_tried_again(app, monkeypatch):
    import sqlite3
    (app / "imports").mkdir()
    f = app / "imports" / "holdings.csv"
    f.write_text("account,symbol,shares,price\nBrokerage,VTI,10,100\nRoth IRA,BND,10,50\n")
    real, calls = db.replace_holdings, []

    def locked(*a, **k):
        calls.append(a)
        if len(calls) == 2:
            raise sqlite3.OperationalError("database is locked")
        return real(*a, **k)
    monkeypatch.setattr(db, "replace_holdings", locked)
    r = autoimport.check()
    assert not r["ok"] and "Nothing was changed" in r["message"] and db.holdings_df().empty
    assert autoimport.check()["ok"] and sorted(db.holdings_df()["symbol"]) == ["BND", "VTI"]
    assert autoimport.check() is None


def test_a_new_row_in_the_table_waits_until_its_filled_in(app):
    import json
    from pathlib import Path
    from streamlit.testing.v1 import AppTest
    db.set_setting("use_internet", "0")
    activity.add(TODAY, 1, "dividend", 25, "VTI")
    at = AppTest.from_file(str(Path(__file__).resolve().parent.parent / "app" / "main.py"), default_timeout=60).run()
    assert not at.exception
    columns = [json.loads(d.proto.columns) for d in at.dataframe if "Counts from" in d.proto.columns]
    assert len(columns) == 1  # else an empty row counts as nothing to save, and goes away at once
    assert {c for c, x in columns[0].items() if x.get("required")} == {"day", "account", "type", "amount"}


@pytest.mark.parametrize("kind, symbol", [("dividend", "VTI"), ("interest", ""), ("fee", "")])
def test_income_whose_date_moved_is_asked_about(app, kind, symbol):
    f = app / "imports" / "activity.csv"
    write(f, f"2026-01-05,Brokerage,,{kind},{symbol},5,,\n")
    autoimport.check_activity()
    write(f, f"2026-01-09,Brokerage,,{kind},{symbol},5,,\n", later=10)
    autoimport.check_activity()
    ask, = activity.repeats()
    assert ask["like"]["day"] == "2026-01-05" and len(activity.entries()) == 1
    activity.answer_repeats([ask["id"]], same=True)
    autoimport.check_activity(force=True)
    assert not activity.repeats() and len(activity.entries()) == 1


def test_a_ticker_spelled_another_way_is_the_same_entry(app):
    f = app / "imports" / "activity.csv"
    trades(f, "2026-01-05,Brokerage,buy,BRK.B,2,500,1000,,\n2026-01-06,Brokerage,dividend,BRK.B,,,5,,\n")
    autoimport.check_activity()
    keys = sorted(activity.entries()["symbol"])
    trades(f, "2026-01-05,Brokerage,buy,BRK-B,2,500,1000,,\n2026-01-06,Brokerage,dividend,BRK/B,,,5,,\n", later=10)
    autoimport.check_activity()
    assert sorted(activity.entries()["symbol"]) == keys == ["BRK.B", "BRK.B"] and not activity.repeats()
    trades(f, "2026-01-07,Brokerage,buy,BRK-B,2,500,1000,,\n", later=20)   # and its date moved
    autoimport.check_activity()
    ask, = activity.repeats()
    assert ask["like"]["symbol"] == "BRK.B" and "symbol" not in ask["changes"]


def test_year_to_date_without_dec_31_starts_at_the_day_before_it(app):
    h = history([("2025-12-20", 1, 90), ("2025-12-29", 1, 100), ("2026-01-05", 1, 110), ("2026-01-06", 1, 111)])
    today = pd.Timestamp("2026-01-06")
    for s in (summary.total_series(h, "YTD", today), activity.series_without_flows(h, activity.entries(), "YTD", today)):
        assert [f"{d:%m-%d}" for d in s["day"]] == ["12-29", "01-05", "01-06"] and list(s["total"]) == [100, 110, 111]
    assert len(summary.total_series(h[h["day"] > "2026"], "YTD", today)) == 2   # nothing saved before this year
    assert len(summary.total_series(h, "1W", today)) == 2                          # the other ranges stay as they were


def test_last_year_buys_say_if_a_gain_is_short_or_long_term(app):
    today = date(2026, 6, 1)
    for day, kind, symbol in (("2025-05-31", "buy", "VTI"), ("2025-06-01", "buy", "BRK.B"), ("2024-01-02", "buy", "BND"), ("2026-02-03", "buy", "BND"),
                              ("2024-01-02", "buy", "SCHD"), ("2026-03-03", "dividend", "SCHD"), ("2026-03-03", "dividend", "QQQ")):
        activity.add(day, 1, kind, 10, symbol)
    b = activity.last_year_buys(today)
    assert sorted(b) == [(1, "BND"), (1, "BRK.B"), (1, "SCHD"), (1, "VTI")]
    assert "likely long term, with no buys" in term_note(b[1, "VTI"]) and "dividends" not in term_note(b[1, "VTI"])
    assert "may be short term, as all" in term_note(b[1, "BRK.B"]) and "Jun 1, 2025" in term_note(b[1, "BRK.B"])
    assert "part may be short term" in term_note(b[1, "BND"])
    assert "reinvested dividends may be short" in term_note(b[1, "SCHD"])
    assert term_note(None) == GAIN_NOTE

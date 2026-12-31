"""Rebuilding activity from a file: what it would change, the choices, and undoing it. All made-up entries."""
import pandas as pd
import pytest

from core import activity, db, rebuild, snapshots

HEAD = "date,account,type,symbol,shares,price,amount,realized_gain,note,id\n"


@pytest.fixture
def app(tmp_path, monkeypatch):
    """A database with the example accounts (1 Brokerage, 2 Roth IRA, 3 Savings)."""
    (tmp_path / "data").mkdir()
    monkeypatch.setenv("PORTFOLIO_DB", str(tmp_path / "data" / "portfolio.db"))
    db.init_db()
    db.set_setting("activity_since", "2026-01-01")
    return tmp_path


def load(text):
    activity.import_data((HEAD + text).encode(), "old.csv", "old.csv", 1.0)


def plan(text):
    return rebuild.plan(activity.parse(HEAD + text)[0])


def go(p, *args):
    return rebuild.apply(p, "new.csv", "new.csv", 2.0, *args)


def table():
    with db.connect() as c:
        return sorted(tuple(r) for r in c.execute("SELECT * FROM activity"))


def shown(*cols):
    return sorted(tuple(None if pd.isna(v) else v for v in r) for r in activity.entries()[list(cols)].astype(object).values.tolist())


FILE = ("2026-01-05,Brokerage,deposit,,,,500,,,\n2026-01-08,Brokerage,buy,VTI,2,100,,,,\n"
        "2026-01-12,Brokerage,sell,VTI,1,110,,,,\n2026-02-20,Brokerage,dividend,VTI,,,3,,,\n")


def test_a_file_that_matches_changes_nothing(app):
    load(FILE)
    before = table()
    p = plan(FILE.replace("500,,,", "500,,Other words,"))
    assert p.same == 4 and not (p.new or p.gains or p.changed or p.missing or p.hidden)
    go(p)
    assert table() == before


def test_wrong_dates_are_put_right_and_can_be_undone(app):
    load(FILE)
    before = table()
    right = FILE.replace("01-05", "01-03").replace("01-08", "01-06").replace("110,,,,", "110,,10,,")
    p = plan(right)
    assert [(x["row"]["type"], x["choice"]) for x in p.changed] == [("buy", rebuild.FILE), ("deposit", rebuild.FILE)] and len(p.gains) == 1
    assert "2 changed" in go(p)
    assert [d for d, in shown("day")] == ["2026-01-03", "2026-01-06", "2026-01-12", "2026-02-20"]
    assert activity.match(activity.parse(HEAD + right)[0])[0].empty and activity.match(activity.parse(HEAD + FILE)[0])[0].empty  # neither file adds any
    again = plan(right)
    assert again.same == 4 and not (again.new or again.changed or again.missing or again.hidden)
    last = activity.last_import()
    assert last["added"] >= 3
    activity.undo_import(last["added_batch"])
    assert table() == before


def test_a_typed_entry_is_kept_once(app):
    load(FILE)
    activity.add("2026-02-01", 1, "deposit", 1300, note="mine")
    p = plan(FILE + "2026-02-01,Brokerage,deposit,,,,1300,,,\n")           # the same date: nothing to ask
    assert p.same == 5 and not (p.new or p.missing)
    later = FILE + "2026-02-08,Brokerage,deposit,,,,1300,,,\n"
    x, = plan(later).changed
    assert x["choice"] == rebuild.MINE and rebuild.typed(x["mine"])
    go(plan(later))
    assert ("2026-02-01", 1300) in shown("day", "amount") and len(activity.entries()) == 5
    assert activity.match(activity.parse(HEAD + later)[0])[0].empty         # it isn't asked about later
    assert plan(later).changed[0]["choice"] == rebuild.MINE


@pytest.mark.parametrize("choice, days", [(rebuild.FILE, ["2026-02-08"]), (rebuild.BOTH, ["2026-02-01", "2026-02-08"])])
def test_the_other_choices_and_undo(app, choice, days):
    load(FILE)
    activity.add("2026-02-01", 1, "deposit", 1300)
    before, later = table(), FILE + "2026-02-08,Brokerage,deposit,,,,1300,,,\n"
    go(plan(later), [choice])
    assert [d for d, a in shown("day", "amount") if a == 1300] == days
    assert activity.match(activity.parse(HEAD + later)[0])[0].empty
    activity.undo_import(activity.last_import()["added_batch"])
    assert table() == before


def test_missing_entries_stay_unless_ticked(app):
    load(FILE + "2026-02-10,Brokerage,transfer_out,,,,12.5,,,\n2026-01-01,Roth IRA,deposit,,,,9,,,\n")
    activity.add("2026-02-11", 1, "deposit", 1300)
    activity.add("2025-12-01", 1, "deposit", 10)                             # from before the file starts
    p = plan(FILE + "2026-02-12,Brokerage,deposit,,,,1305,,,\n")
    assert [(x["amount"], rebuild.typed(x), bool(x["similar"])) for x in p.missing] == [(1300, True, True), (12.5, False, False)]
    before = table()
    go(p)
    assert len(activity.entries()) == 9
    activity.undo_import(activity.last_import()["added_batch"])
    assert table() == before
    assert "1 added, 2 removed" in go(p, None, {x["id"] for x in p.missing})
    assert sorted(a for a, in shown("amount")) == [3, 9, 10, 110, 200, 500, 1305]
    activity.add("2026-02-15", 1, "fee", 1)                                  # it can get the number of the deleted one
    activity.undo_import(activity.last_import()["added_batch"])
    assert sorted(a for a, in shown("amount")) == [1, 3, 9, 10, 12.5, 110, 200, 500, 1300]


def test_a_deleted_entry_comes_back_only_if_ticked(app):
    load(FILE)
    e = activity.entries()
    activity.save(e[activity.COLUMNS], e[e["type"] != "dividend"][activity.COLUMNS])
    before, p = table(), plan(FILE)
    assert [x["row"]["type"] for x in p.hidden] == ["dividend"] and not p.new
    go(p)
    assert table() == before
    go(p, [], set(), {0})
    assert len(activity.entries()) == 4
    activity.undo_import(activity.last_import()["added_batch"])
    assert table() == before


def test_an_edited_entry_starts_on_yours(app):
    load(FILE)
    with db.connect() as c:
        c.execute("UPDATE activity SET amount = 450 WHERE type = 'deposit'")
    x, = plan(FILE).changed
    assert x["choice"] == rebuild.MINE and x["changes"] == {"amount": 500}
    go(plan(FILE), [rebuild.FILE])
    assert plan(FILE).same == 4


def test_a_waiting_repeat_is_answered(app):
    load(FILE)
    load(FILE.replace("01-05", "01-09"))
    assert len(activity.repeats()) == 1
    go(plan(FILE.replace("01-05", "01-09")))
    assert not activity.repeats() and ("2026-01-09", 500) in shown("day", "amount") and len(activity.entries()) == 4


def test_equal_fills_are_all_kept(app):
    two = "2026-01-08,Brokerage,buy,VTI,1,100,,,,\n" * 2
    load(two)
    assert plan(two).same == 2
    assert len(plan(two + two[:len(two) // 2]).new) == 1 and len(plan(two[:len(two) // 2]).missing) == 1


def test_a_failure_changes_nothing(app, monkeypatch):
    load(FILE)
    before, p = table(), plan(FILE.replace("01-05", "01-03") + "2026-02-21,Brokerage,fee,,,,1,,,\n")
    monkeypatch.setattr(rebuild.json, "dumps", lambda *_: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        go(p)
    assert table() == before


def test_the_backup_keeps_five(app):
    (app / "backups").mkdir()
    for d in range(1, 7):
        (app / "backups" / f"portfolio-before-rebuild-2026-01-0{d}-000000.db").write_bytes(b"x")
    (app / "backups" / "mine.db").write_bytes(b"x")
    name = snapshots.before_rebuild()
    have = sorted(x.name for x in (app / "backups").iterdir())
    assert name in have and "mine.db" in have and len(have) == 6


def test_dividends_and_interest_with_a_moved_date_are_paired(app):
    old = "2026-02-20,Brokerage,dividend,VTI,,,3,,,\n2026-02-20,Brokerage,dividend,BND,,,3,,,\n2026-02-20,Brokerage,interest,,,,1,,,\n2026-02-20,Brokerage,fee,,,,5,,,\n"
    load(old)
    before, p = table(), plan(old.replace("02-20", "02-22"))
    assert len(p.changed) == 4 and not (p.new or p.missing) and {x["choice"] for x in p.changed} == {rebuild.FILE}
    assert all(x["row"]["symbol"] == x["mine"]["symbol"] for x in p.changed)
    go(p)
    assert {d for d, in shown("day")} == {"2026-02-22"} and len(activity.entries()) == 4
    activity.undo_import(activity.last_import()["added_batch"])
    assert table() == before
    assert len(plan(old.replace("VTI", "VXUS").replace("02-20", "02-22")).new) == 1  # another ticker isn't the same dividend

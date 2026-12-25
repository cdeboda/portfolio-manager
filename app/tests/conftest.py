"""Test setup: a new install starts with no accounts, so tests get three example accounts."""
import pytest

from portfolio import db

_real_init_db = db.init_db


def _init_db_with_examples(path=None):
    _real_init_db(path)
    with db.connect(path) as c:
        if c.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 0:
            c.executemany(
                "INSERT INTO accounts(name, number, tax_type, excluded, goal_name) VALUES (?,?,?,?,?)",
                [("Brokerage", None, "taxable", 0, None), ("Roth IRA", None, "roth", 0, None),
                 ("Savings", "9012", "taxable", 1, "Emergency fund")],
            )


@pytest.fixture(autouse=True)
def _example_accounts(monkeypatch):
    monkeypatch.setattr(db, "init_db", _init_db_with_examples)

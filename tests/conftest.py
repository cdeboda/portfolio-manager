"""Test setup: a new install starts with no accounts, so tests get three example accounts."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))  # the app's code lives in app/core

from core import db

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


def latest_day(at) -> dict:
    """The newest day's texts at the top of Value over time, in an AppTest page."""
    import pyarrow as pa
    for chart in at.get("vega_lite_chart"):
        for d in chart.proto.datasets:
            df = pa.ipc.open_stream(d.data.data).read_pandas()
            if "since_label" in df:
                return df.iloc[-1].to_dict()
    raise AssertionError("Value over time isn't on the page")


@pytest.fixture(autouse=True)
def _example_accounts(monkeypatch):
    monkeypatch.setattr(db, "init_db", _init_db_with_examples)

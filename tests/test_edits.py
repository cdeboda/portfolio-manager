"""Unsaved table edits put onto newer data (core/edits.py)."""
import pandas as pd

from core import edits

BEFORE = pd.DataFrame({"symbol": ["AAA", "BBB", "CCC"], "shares": [1.0, 2.0, 3.0], "price": [10.0, 20.0, 30.0]})
NOW = pd.DataFrame({"symbol": ["CCC", "AAA", "BBB"], "shares": [3.0, 1.0, 2.0], "price": [99.0, 11.0, 21.0]})  # new prices, another order


def test_an_edit_follows_its_row_and_keeps_the_new_prices():
    edited = BEFORE.copy()
    edited.loc[0, "shares"] = 5.0
    table, labels, changed, lost = edits.merge(BEFORE, edited, [0, 1, 2], NOW, "symbol")
    assert changed and not lost and labels == [0, 1, 2]
    assert dict(zip(table["symbol"], table["shares"])) == {"AAA": 5.0, "BBB": 2.0, "CCC": 3.0}
    assert list(table["price"]) == [99.0, 11.0, 21.0]


def test_deleted_and_added_rows_are_kept():
    edited = pd.concat([BEFORE.iloc[:2], pd.DataFrame({"symbol": ["NEW"], "shares": [7.0], "price": [None]})], ignore_index=True)
    labels = edits.rows_left([0, 1, 2], [2], 3)
    assert labels == [0, 1, None]
    table, labels, changed, lost = edits.merge(BEFORE, edited, labels, NOW, "symbol")
    assert changed and not lost and list(table["symbol"]) == ["AAA", "BBB", "NEW"] and labels == [1, 2, None]
    assert edits.index_for(labels, 3) == [1, 2, 3]


def test_a_changed_row_that_is_gone_is_reported_and_new_rows_come_in():
    edited = BEFORE.copy()
    edited.loc[0, "shares"] = 5.0
    now = pd.DataFrame({"symbol": ["BBB", "DDD"], "shares": [2.0, 4.0], "price": [20.0, 40.0]})
    table, labels, changed, lost = edits.merge(BEFORE, edited, [0, 1, 2], now, "symbol")
    assert lost == ["AAA"] and not changed and list(table["symbol"]) == ["BBB", "DDD"]


def test_empty_cells_arent_changes():
    a = pd.DataFrame({"id": [1, 2], "note": [None, "x"]})
    table, _, changed, _ = edits.merge(a, a.copy(), [0, 1], a.iloc[::-1].reset_index(drop=True), "id")
    assert not changed and list(table["id"]) == [2, 1]

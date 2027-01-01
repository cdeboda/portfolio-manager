"""Unsaved changes in a table, put onto its newest data: used when prices, an import or a renamed group change the data under them."""
from __future__ import annotations

import pandas as pd


def rows_left(labels: list, deleted, count: int) -> list:
    """Where each row of an edited table (with `count` rows) comes from: its row number in the data, or None for an added row.
    `labels` says that for the table before the edit, and `deleted` are the row numbers taken out of it. Added rows come last."""
    gone = set(deleted or [])
    left = [x for i, x in enumerate(labels) if i not in gone]
    return left + [None] * (count - len(left))


def index_for(labels: list, rows: int) -> list[int]:
    """Row labels for an edited table, so each row has the label it has in the data (of `rows` rows) and added ones get new labels."""
    out, new = [], rows
    for x in labels:
        out.append(new if x is None else x)
        new += x is None
    return out


def _same(a, b) -> bool:
    if pd.isna(a) or pd.isna(b):
        return bool(pd.isna(a) and pd.isna(b))
    return bool(a == b)


def merge(before: pd.DataFrame, edited: pd.DataFrame, labels: list, now: pd.DataFrame, row_id: str) -> tuple[pd.DataFrame, list, bool, list]:
    """Put the changes between `before` and `edited` onto `now`, finding each row by its `row_id` in the data, not by its place.

    `labels` are the edited rows' row numbers in `before` (see rows_left). Returns (the new table, its rows' numbers in `now`,
    whether it has any change, the ids of changed rows that aren't in `now` any more)."""
    old, new, mine = before.to_dict("records"), now.to_dict("records"), edited.to_dict("records")
    place = {r[row_id]: i for i, r in enumerate(old)}
    kept = {x: mine[i] for i, x in enumerate(labels) if x is not None}
    changes = {i: {c: v for c, v in r.items() if c in old[i] and not _same(old[i][c], v)} for i, r in kept.items()}
    rows, out, changed = [], [], False
    for n, r in enumerate(new):
        i = place.get(r[row_id])
        if i is not None and i not in kept:  # its row was deleted
            changed = True
            continue
        edits = {c: v for c, v in changes.get(i, {}).items() if c in r}
        changed = changed or bool(edits)
        rows.append({**r, **edits})
        out.append(n)
    for i, x in enumerate(labels):
        if x is None:
            rows.append({c: mine[i].get(c) for c in now.columns})
            out.append(None)
            changed = True
    table = pd.DataFrame(rows, columns=now.columns)
    for c in now.columns:  # the edited table's types fit what was typed
        kind = edited[c].dtype if c in edited else now[c].dtype
        try:
            table[c] = table[c].astype(kind)
        except (TypeError, ValueError):
            pass
    here = {r[row_id] for r in new}
    return table, out, changed, [old[i][row_id] for i, e in changes.items() if e and old[i][row_id] not in here]

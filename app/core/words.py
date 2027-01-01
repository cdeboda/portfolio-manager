"""Small wording helpers."""
from __future__ import annotations


def count(n: int, word: str) -> str:
    """"1 ticker", "3 tickers"."""
    return f"{n} {word}{'' if n == 1 else 's'}"

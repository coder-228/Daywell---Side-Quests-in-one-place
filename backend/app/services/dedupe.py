"""Duplicate detection between new email-derived items, existing open tasks and other inbox items."""
import re
from difflib import SequenceMatcher
from typing import Iterable, Optional

_STOP = {"the", "a", "an", "to", "for", "of", "and", "on", "in", "your", "please", "re", "fwd", "fw"}


def _normalise(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (title or "").lower()).strip()


def _tokens(title: str) -> set:
    return {t for t in _normalise(title).split() if t not in _STOP}


def similar(a: str, b: str) -> bool:
    na, nb = _normalise(a), _normalise(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if SequenceMatcher(None, na, nb).ratio() >= 0.82:
        return True
    ta, tb = _tokens(a), _tokens(b)
    return bool(ta and tb) and len(ta & tb) / len(ta | tb) >= 0.75


def find_duplicate(title: str, candidates: Iterable[tuple[int, str]]) -> Optional[int]:
    """candidates: (id, title) pairs. Returns the id of the first similar one."""
    for ident, other in candidates:
        if similar(title, other):
            return ident
    return None

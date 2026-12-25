"""Who a message mentions."""
from __future__ import annotations

from collections.abc import Iterable
import re

from app.models import Participant

MENTION_RE = re.compile(r"(?<![\w@.])@([\w-]+)")


def mentioned_ids(content: str, people: Iterable[Participant]) -> list[str]:
    """Ids for each `@handle`, or `@firstname` when exactly one active person has that first name."""
    names = {m.lower().rstrip("-_") for m in MENTION_RE.findall(content or "")}
    if not names:
        return []
    active = [p for p in people if p.is_active and p.kind == "human"]
    by_handle = {p.handle.lower(): p.id for p in active}
    by_first: dict[str, list[str]] = {}
    for p in active:
        if p.name.split():
            by_first.setdefault(p.name.split()[0].lower(), []).append(p.id)
    found = []
    for name in sorted(names):
        if name in by_handle:
            found.append(by_handle[name])
        elif len(by_first.get(name, [])) == 1:
            found.append(by_first[name][0])
    return list(dict.fromkeys(found))

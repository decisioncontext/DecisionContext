from __future__ import annotations

import difflib
import re


def generate_unified_diff(before: str, after: str, filename: str = "living_spec.md") -> str:
    # Without line endings: a missing newline at the end must not show the last line as changed.
    before_lines = (before or "").splitlines()
    after_lines = (after or "").splitlines()
    diff = difflib.unified_diff(
        before_lines,
        after_lines,
        fromfile=f"a/{filename}",
        tofile=f"b/{filename}",
        lineterm="",
    )
    return "\n".join(diff)


# Headings under which people already keep what "## Decisions & Updates" is for.
_DECISION_HEADINGS = {"decisions", "decision log", "key decisions", "decisions made"}


def apply_spec_section_patch(
    current_spec: str,
    section_heading: str,
    addition_lines: list[str] | None = None,
    replacements: list[tuple[str, str]] | None = None,
) -> str:
    """Apply structured markdown additions or regex/literal replacements cleanly."""
    updated = current_spec or ""

    if replacements:
        for pattern, repl in replacements:
            updated_new = re.sub(pattern, repl, updated, flags=re.IGNORECASE)
            updated = updated_new

    if addition_lines:
        clean_additions = [line.rstrip() for line in addition_lines if line.strip()]
        if not clean_additions:
            return updated

        heading_clean = section_heading.strip()
        if not heading_clean.startswith("#"):
            heading_clean = f"## {heading_clean}"

        lines = updated.splitlines()
        heading_title_lower = heading_clean.lstrip("#").strip().lower()
        titles = [
            (i, line.strip().lstrip("#").strip().rstrip(":").lower())
            for i, line in enumerate(lines)
            if line.strip().startswith("#")
        ]
        heading_idx = next((i for i, title in titles if title == heading_title_lower), None)
        if heading_idx is None and heading_title_lower == "decisions & updates":
            heading_idx = next((i for i, title in titles if title in _DECISION_HEADINGS), None)

        if heading_idx is not None:
            insert_at = len(lines)
            level = len(lines[heading_idx].strip()) - len(lines[heading_idx].strip().lstrip("#"))
            for j in range(heading_idx + 1, len(lines)):
                if re.match(rf"\s*#{{1,{max(level, 2)}}}\s", lines[j]):
                    insert_at = j
                    break
            # Avoid duplicate identical lines inside that section
            section_slice = "\n".join(lines[heading_idx:insert_at])
            to_insert = [ln for ln in clean_additions if ln not in section_slice]
            if to_insert:
                while insert_at > heading_idx + 1 and lines[insert_at - 1].strip() == "":
                    insert_at -= 1
                spacer = [] if insert_at >= len(lines) or lines[insert_at].strip() == "" else [""]
                new_lines = lines[:insert_at] + to_insert + spacer + lines[insert_at:]
                updated = "\n".join(new_lines).strip() + "\n"
        else:
            block = "\n".join([heading_clean] + clean_additions)
            updated = (updated.rstrip() + "\n\n" + block + "\n").lstrip()

    return updated


def add_reviewer_note(before: str, after: str, note: str) -> str:
    """Put what a reviewer added right under the point it belongs to, or with the decisions."""
    lines = (after or "").splitlines()
    added = [
        i
        for start, end in (
            (j1, j2)
            for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(
                None, (before or "").splitlines(), lines, autojunk=False
            ).get_opcodes()
            if tag in ("insert", "replace")
        )
        for i in range(start, end)
        if lines[i].strip()
    ]
    point = re.match(r"(\s*)([-*+]|\d+[.)])\s", lines[added[-1]]) if added else None
    if point is None:
        return apply_spec_section_patch(after, "## Decisions & Updates", addition_lines=[f"- {note}"])
    indent = point.group(1) + " " * (len(point.group(2)) + 1)
    lines.insert(added[-1] + 1, f"{indent}- {note}")
    return "\n".join(lines) + ("\n" if after.endswith("\n") else "")


def _change_hunks(base: list[str], other: list[str]) -> list[tuple[int, int, list[str]]]:
    matcher = difflib.SequenceMatcher(None, base, other, autojunk=False)
    return [
        (i1, i2, other[j1:j2])
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    ]


def _hunks_conflict(a: tuple[int, int, list[str]], b: tuple[int, int, list[str]]) -> bool:
    if a == b:
        return False
    a1, a2, _ = a
    b1, b2, _ = b
    if a1 == a2 and b1 == b2:
        return False  # two insertions at the same point: keep both
    if a1 == a2:
        return b1 < a1 < b2
    if b1 == b2:
        return a1 < b1 < a2
    return a1 < b2 and b1 < a2


def _without_shared_opening(
    hunk: tuple[int, int, list[str]], theirs: list[tuple[int, int, list[str]]]
) -> tuple[int, int, list[str]]:
    """Two proposals that both add the same new section must not leave its heading there twice."""
    start, end, lines = hunk
    if start != end:
        return hunk
    for t1, t2, t_lines in theirs:
        if (t1, t2) != (start, end) or t_lines == lines:
            continue
        shared = 0
        while shared < min(len(lines), len(t_lines)) and lines[shared] == t_lines[shared]:
            shared += 1
        if any(line.startswith("#") for line in lines[:shared]):
            return start, end, lines[shared:]
    return hunk


def merge_spec_change(base: str, proposed: str, current: str) -> str | None:
    """Three-way merge: apply the base->proposed change onto `current`.

    A proposal records the spec it was written against (`base`). If the spec has
    moved on since, replay only the proposal's own edits on top of the current text
    instead of replacing it, so earlier approvals are never silently discarded.
    Returns None when both sides edited the same lines (a real conflict).
    """
    base = base or ""
    proposed = proposed or ""
    current = current or ""
    if current == base or current == proposed:
        return proposed
    if proposed == base:
        return current

    base_lines = base.splitlines()
    theirs = _change_hunks(base_lines, current.splitlines())
    ours = _change_hunks(base_lines, proposed.splitlines())
    for o in ours:
        if any(_hunks_conflict(o, t) for t in theirs):
            return None

    ours = [_without_shared_opening(o, theirs) for o in ours]

    # Current edits first, so for same-point insertions earlier approvals stay above.
    tagged = [(h, 0) for h in theirs] + [(h, 1) for h in ours if h not in theirs]
    tagged.sort(key=lambda item: (item[0][0], item[0][1], item[1]))

    out: list[str] = []
    pos = 0
    for (i1, i2, lines), _src in tagged:
        if i1 > pos:
            out.extend(base_lines[pos:i1])
        out.extend(lines)
        pos = max(pos, i2)
    out.extend(base_lines[pos:])
    merged = "\n".join(out)
    if proposed.endswith("\n") or current.endswith("\n"):
        merged += "\n"
    return merged

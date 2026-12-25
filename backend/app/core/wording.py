"""Small helpers for sentences people read in the app."""
from __future__ import annotations

import re


def count(n: int, singular: str, plural: str | None = None) -> str:
    """`count(1, "task")` -> "1 task", `count(3, "reply", "replies")` -> "3 replies"."""
    return f"{n} {singular if n == 1 else (plural or singular + 's')}"


def shorten(text: str, limit: int) -> str:
    """Cut at a word, with an ellipsis, so a title never ends mid-word."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    return (cut.rsplit(" ", 1)[0] if " " in cut else cut).rstrip(" ,.;:-") + "…"


def plain_text(markdown: str) -> str:
    """Markdown without its marks. Links keep their text and snake_case keeps its underscores."""
    text = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", markdown)
    return re.sub(r"[*`]|(?<!\w)_|_(?!\w)", "", text)


def first_sentence(spec: str) -> str:
    """The document's first line of plain text, or nothing."""
    for line in spec.splitlines():
        text = plain_text(line).strip()
        if text and not text.startswith(("#", "-", "|", ">", "```", "Created by ")):
            return shorten(text, 300)
    return ""


def opening_summary(spec: str, author: str) -> str:
    """A new project's summary: what its author wrote, before anyone or any AI has updated it."""
    return first_sentence(spec) or f"{author} just started this. Write what it is about in the document."


def proposal_summary(mutations: list) -> str:
    """One line for a group of proposed changes, led by the change itself."""
    spec = next((m for m in mutations if m.target_type == "living_spec"), None)
    tasks = sum(1 for m in mutations if m.target_type == "execution_task")
    if spec is None:
        return f"Add {count(tasks, 'task')}"
    return spec.title + (f", and add {count(tasks, 'task')}" if tasks else "")

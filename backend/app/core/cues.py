"""What people say when they decide something or take on work, in any kind of company.

Used where no AI has read the text: to choose which messages are worth an AI call, and to
do the same job without AI. Whole words only: "prod" must not match "product".
"""
from __future__ import annotations

from functools import lru_cache
import re

_WE = r"(?:we(?:['’](?:re|ve|ll))?|i(?:['’](?:m|ve|ll))?|the (?:client|customer|team|board|clinic|supplier)|they)"
_DECISION = re.compile(
    "|".join(
        (
            r"\bdecision:",
            r"\b(?:decided|agreed|chose|settled) (?:to|on|that|not|against|the|a|an)\b",
            rf"\b{_WE} (?:have |has |all )?(?:decided|agreed|chose|chosen|approved|signed off|picked|rejected)\b",
            r"\blet['’]?s (?:go with|go for|use|drop|postpone|delay|move|keep|stick with|switch|launch|start|stop|skip)\b",
            r"\b(?:going|go|went) with\b",
            rf"\b{_WE} (?:are |is )?(?:not )?(?:going to|dropping|switching|moving|postponing|delaying|cancell?ing|launching|stopping|keeping)\b",
            r"\bwe (?:will|won['’]t|must|need to|have to)\b|\bwe['’]ll\b",
            r"\b(?:from now on|as of|starting|effective) (?:\w+ ){0,3}(?:we|every|all|no|each)\b|\bfrom now on\b",
            r"\b(?:is|are) (?:now|no longer|postponed|cancelled|canceled|approved|moved to|due)\b",
            r"\bnew (?:\w+ ){1,3}(?:is|are|will be)\b",
            r"\b(?:price|prices|budget|deadline|launch|date|fee|limit|target|delivery)\b.{0,40}\b(?:goes?|going|moves?|moved|changes?|changed|drops?|rises?|set) (?:up |down |back )?to\b",
            # The same in German, French and Spanish.
            r"\bwir (?:haben (?:uns )?(?:\w+ ){0,6}(?:entschieden|beschlossen|vereinbart)|nehmen|verschieben)\b|\bhaben entschieden\b",
            r"\b(?:on a|nous avons) (?:décidé|choisi|convenu)\b",
            r"\b(?:hemos |se ha )?(?:decidido|decidimos|acordado|acordamos)\b",
        )
    ),
    re.IGNORECASE,
)
_WORK = (
    "add|arrange|ask|benchmark|book|build|buy|call|change|check|clean|contact|create|cut|deploy|design|draft|email|file|"
    "finish|fix|get|hire|implement|install|invite|launch|make|migrate|order|organi[sz]e|pack|pay|plan|post|prepare|print|"
    "publish|record|remove|rename|replace|review|run|schedule|send|set up|ship|sign|store|test|tell|tighten|train|"
    "translate|update|verify|visit|write"
)
_ACTION = re.compile(
    rf"\b(?:action item|follow up|to-?do)\b"
    rf"|\b(?:will|['’]ll|must|need(?:s)? to|ha(?:s|ve) to|should|please|can you|let['’]?s|to|and) (?:also |then |now )?(?:{_WORK})\b"
    rf"|^\W*(?:@\w+\W+)*(?:{_WORK})\b",
    re.IGNORECASE,
)
_REFUSAL = re.compile(r"\b(?:not|never|no longer|won['’]t|don['’]t|stop|dropping|against)\b", re.IGNORECASE)


@lru_cache(maxsize=64)
def _terms(terms: tuple[str, ...]) -> re.Pattern[str]:
    return re.compile(r"(?<!\w)(?:" + "|".join(re.escape(t.strip()) for t in terms) + r")(?!\w)", re.IGNORECASE)


def has_term(text: str, terms: tuple[str, ...]) -> bool:
    return bool(_terms(terms).search(text or ""))


def sounds_decided(text: str) -> bool:
    return bool(_DECISION.search(text or ""))


def sounds_like_work(text: str) -> bool:
    """Is there something to do? "We will not offer refunds" is a decision with nothing to do."""
    return any(
        _ACTION.search(part) and not _REFUSAL.search(part)
        for part in re.split(r"[;.!?\n]|,|\bbecause\b|\bso\b", text or "")
    )


def takes_on_work(text: str) -> bool:
    """In a call: someone commits to something, or is asked to."""
    return bool(
        re.search(
            r"\b(?:action item|follow up|to-?do:|to do:|will take|i(?:['’]ll| will| can)|can you|could you|please)\b"
            r"|^(?!we\b|it\b|they\b|that\b|this\b|there\b)\w+,? (?:will|please|can you)\b",
            text or "",
            re.IGNORECASE,
        )
    )


def named_person(text: str, people: list[tuple[str, str, str]], speaker_id: str | None = None) -> str | None:
    """Who takes it on: "@sam", "Sam will ...", or the speaker for "I'll ...". `people` is (id, handle, name)."""
    for pid, handle, _ in people:
        if re.search(rf"@{re.escape(handle)}(?![\w-])", text or "", re.IGNORECASE):
            return pid
    if speaker_id and re.search(r"\bi(?:['’]ll| will| can take| am going to|['’]m going to)\b", text or "", re.IGNORECASE):
        return speaker_id
    hits = []
    for pid, _, name in people:
        first = (name or "").split(" ")[0]
        if len(first) > 1:
            found = re.search(
                rf"(?<!\w){re.escape(first)}(?:,? (?:will|can you|please|should|must|needs? to|has to|takes?)\b|['’]ll\b)",
                text or "",
                re.IGNORECASE,
            )
            if found:
                hits.append((found.start(), pid))
    first_hits = [pid for pos, pid in hits if pos == min(p for p, _ in hits)] if hits else []
    return first_hits[0] if len(first_hits) == 1 else None  # two people called Sam: ask, don't guess


_WHEN = re.compile(
    r"\b(?:today|tonight|tomorrow|this (?:week|month|morning|afternoon)|next (?:week|month)|"
    r"(?:by|on|before|until) (?:\d|the end|mon|tue|wed|thu|fri|sat|sun|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec))",
    re.IGNORECASE,
)


def assigns_work(text: str) -> bool:
    """A message that hands out work: "Kai will call the printer", "I'll send the quote by Friday"."""
    if not (takes_on_work(text) and sounds_like_work(text)):
        return False
    # "I'll check" is small talk until it has a time.
    return bool(_WHEN.search(text)) or not re.match(r"\W*i\b", text, re.IGNORECASE)


_COMMON = frozenset(
    "a about after ahead all also an and are as at be been but by can decided decision agreed for from going has have i if in "
    "instead into is it its just let lets ll more new no not now of on only or our out per please re s should so than that the "
    "their them then there these they this to up us use ve was we were will with you your from call approved chose must need".split()
)
_TIMES = frozenset(
    "monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september "
    "october november december one two three four five six seven eight nine ten twice once daily weekly monthly".split()
)


def topic_words(text: str) -> set[str]:
    """Words that say what a text is about."""
    return {w for w in _parts(text.replace("instead of", " "))[0] if len(w) > 2 and w not in _GREETINGS}


_GREETINGS = frozenset(
    "hello hi hey dear regard thank thanks best kind click here win free team email mail message update note see get next "
    "week day date time today tomorrow new project work start info question help document write page".split()
)


def _parts(text: str) -> tuple[set[str], set[str]]:
    """(what it is about, its numbers and dates), without the reason."""
    text = re.split(r"\(why:|\bbecause\b|\bsince\b|\binstead of\b|\brather than\b", text, flags=re.IGNORECASE)[0]
    words = {w.rstrip("s") if len(w) > 3 else w for w in re.findall(r"\w+", text.lower()) if w not in _COMMON}
    values = {w for w in words if w[0].isdigit() or w in _TIMES}
    return words - values, values


def _starts_alike(new: str, old: str, shared: set[str]) -> bool:
    """"Admin requests time out" is a rule of its own beside "Requests time out", not a change to it."""
    first = [next((w for w in re.findall(r"\w+", t.lower()) if _parts(w)[0]), "") for t in (new, old)]
    return all(_parts(w)[0] <= shared for w in first)


def replaced_line(new: str, document: str) -> str | None:
    """The one earlier decision in the document that `new` changes, or nothing when that is not clear.

    Clear means: the same subject with another number or date, or the thing named in "instead of X" or "moved from X to Y".
    A person still sees the old line crossed out before approving.
    """
    subject, values = _parts(new)
    dropped = re.search(r"\b(?:instead of|rather than)\s+(.+?)(?:\bbecause\b|\(why:|[.;,]|$)", new, re.IGNORECASE)
    dropped = dropped or re.search(
        r"\b(?:mov|chang|switch|rais|lower|increas|reduc|migrat|go)\w*\s+from\s+(.+?)\s+to\b", new, re.IGNORECASE
    )
    dropped_words = set().union(*_parts(dropped[1])) if dropped else set()
    found = []
    for line in document.splitlines():
        if not re.match(r"\s*[-*]\s+\S", line):
            continue
        old_subject, old_values = _parts(line.strip(" -*"))
        smaller = min(len(subject), len(old_subject))
        shared = len(subject & old_subject)
        same_subject = shared >= 2 and shared / smaller >= 0.8
        same_rule = subject <= old_subject and _starts_alike(new, line, subject & old_subject)
        if same_subject and same_rule and values and old_values and not values <= old_values:
            found.append((shared / max(len(subject), len(old_subject)), line))
        elif dropped_words and dropped_words <= (old_subject | old_values) and (subject & old_subject) - dropped_words:
            found.append((1.0, line))
    best = [line for score, line in found if score == max(s for s, _ in found)]
    return best[0] if len(best) == 1 else None

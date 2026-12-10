"""Deterministic English rule parser (Rule Language §1.7 & §2).

Translates natural English rule descriptions written by the risk desk into exact
structured rule ASTs:
  { "when": condition, "then": { "decision", "reason", "freeze" }, "stop": bool }
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.models import CompilationError, RuleOutcome

# ---------------------------------------------------------------------------
# Published enum & plain-word lookup tables (Rule Language §1.7 & §2)
# ---------------------------------------------------------------------------

EVENT_TYPE_WORDS: list[tuple[str, str]] = [
    ("mfs cash-out", "MFS_CASHOUT"),
    ("mfs cashout", "MFS_CASHOUT"),
    ("mfs cash out", "MFS_CASHOUT"),
    ("cash-out", "MFS_CASHOUT"),
    ("cashout", "MFS_CASHOUT"),
    ("card payment", "CARD_TXN"),
    ("card transaction", "CARD_TXN"),
    ("bill payment", "BILL_PAY"),
    ("salary credit", "SALARY_CREDIT"),
    ("incoming remittance", "REMITTANCE_IN"),
    ("remittance", "REMITTANCE_IN"),
    ("device change", "DEVICE_CHANGE"),
    ("sim swap", "SIM_SWAP"),
    ("password reset", "PASSWORD_RESET"),
    ("beneficiary add", "BENEFICIARY_ADD"),
    ("analyst verdict", "ANALYST_VERDICT"),
    ("transfer", "TRANSFER"),
    ("login", "LOGIN"),
]

RAIL_WORDS: dict[str, str] = {
    "npsb": "NPSB",
    "beftn": "BEFTN",
    "rtgs": "RTGS",
    "internal": "INTERNAL",
}

SEGMENT_WORDS: list[tuple[str, str]] = [
    ("expat family", "EXPAT_FAMILY"),
    ("expat_family", "EXPAT_FAMILY"),
    ("expat", "EXPAT_FAMILY"),
    ("student", "STUDENT"),
    ("salaried", "SALARIED"),
    ("business", "BUSINESS"),
    ("elderly", "ELDERLY"),
    ("general", "GENERAL"),
]

AGE_BAND_PATTERNS: list[tuple[str, str]] = [
    (r"\b18\s*(?:-|–|to)\s*25\b", "18-25"),
    (r"\b26\s*(?:-|–|to)\s*35\b", "26-35"),
    (r"\b36\s*(?:-|–|to)\s*45\b", "36-45"),
    (r"\b46\s*(?:-|–|to)\s*59\b", "46-59"),
    (r"\b60\+", "60+"),
    (r"\b(?:aged?\s+)?60\s+(?:__OR_MORE__|__OR_OLDER__|or\s+more|or\s+older)\b", "60+"),
    (r"\b(?:aged?\s+)at\s+least\s+60\b", "60+"),
]

ENTRY_MODE_WORDS: list[tuple[str, str]] = [
    ("point of sale", "POS"),
    ("point-of-sale", "POS"),
    ("in-person", "POS"),
    ("pos", "POS"),
    ("online", "ONLINE"),
]

VERDICT_WORDS: dict[str, str] = {
    "fraud": "FRAUD",
    "legit": "LEGIT",
    "legitimate": "LEGIT",
}

REASON_PATTERNS: list[tuple[str, str]] = [
    (r"\baccount\s+takeover\b", "ACCOUNT_TAKEOVER"),
    (r"\bmule\s+activity\b", "MULE_ACTIVITY"),
    (r"\bsocial\s+engineering\s+scam\b", "SOCIAL_ENGINEERING_SCAM"),
    (r"\bcard\s+testing\b", "CARD_TESTING"),
    (r"\bdormant\s+reactivation\b", "DORMANT_REACTIVATION"),
    (r"\bno\s+fraud\s+reason\b", "NONE"),
]

SPOKEN_COUNT_WORDS = (
    r"(?:two|three|four|five|six|seven|eight|nine|ten|\d+)"
)


@dataclass
class ParseContext:
    strings: list[str]
    lists: list[list[Any]]


# ---------------------------------------------------------------------------
# Step 1: Quote masking
# ---------------------------------------------------------------------------

def _mask_quotes(text: str) -> tuple[str, list[str]]:
    """Replace double-quoted strings with __STR_i__ placeholders, keeping exact content."""
    strings: list[str] = []
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"':
            j = i + 1
            buf: list[str] = []
            while j < n:
                if text[j] == "\\" and j + 1 < n and text[j + 1] in ('"', "\\"):
                    buf.append(text[j + 1])
                    j += 2
                elif text[j] == '"':
                    break
                else:
                    buf.append(text[j])
                    j += 1
            if j < n and text[j] == '"':
                idx = len(strings)
                strings.append("".join(buf))
                out.append(f"__STR_{idx}__")
                i = j + 1
                continue
        out.append(ch)
        i += 1
    return "".join(out), strings


# ---------------------------------------------------------------------------
# Step 2: Outcome & Stop extraction and condition/outcome separation
# ---------------------------------------------------------------------------

STOP_TRUE_RE = re.compile(
    r"\b(?:don['’]?t|do\s+not|never)\s+check\s+(?:any\s+)?(?:further|more|other|later|remaining)\s+rules?\b",
    re.I,
)
STOP_FALSE_RE = re.compile(
    r"\b(?:keep|continue)\s+checking\s+(?:the\s+rest|further\s+rules?|other\s+rules?|remaining\s+rules?)\b",
    re.I,
)

# Standalone trailing stop sentence (e.g. "Once that matches, don't check any further rules.")
TRAILING_STOP_SENTENCE_RE = re.compile(
    r"[.;]\s*(?:(?:once|when|if|after)\s+(?:that|this|it)\s+(?:matches|fires|triggers|happens)\s*,?\s*)?"
    r"(?:(?:don['’]?t|do\s+not|never)\s+check\s+(?:any\s+)?(?:further|more|other|later|remaining)\s+rules?"
    r"|(?:keep|continue)\s+checking\s+(?:the\s+rest|further\s+rules?|other\s+rules?|remaining\s+rules?))"
    r"\s*\.?\s*$",
    re.I,
)

INLINE_STOP_TAIL_RE = re.compile(
    r"(?:,?\s*(?:and\s+)?)"
    r"(?:(?:don['’]?t|do\s+not|never)\s+check\s+(?:any\s+)?(?:further|more|other|later|remaining)\s+rules?"
    r"|(?:keep|continue)\s+checking\s+(?:the\s+rest|further\s+rules?|other\s+rules?|remaining\s+rules?))"
    r"\s*\.?\s*$",
    re.I,
)


def _extract_stop_flag(text: str) -> tuple[bool, str]:
    """Extract stop flag (True/False) and strip any trailing stop sentence."""
    has_true = bool(STOP_TRUE_RE.search(text))
    has_false = bool(STOP_FALSE_RE.search(text))
    if has_true and not has_false:
        stop = True
    elif has_false and not has_true:
        stop = False
    elif has_true and has_false:
        # Take whichever appears last
        m_t = list(STOP_TRUE_RE.finditer(text))[-1].start()
        m_f = list(STOP_FALSE_RE.finditer(text))[-1].start()
        stop = m_t > m_f
    else:
        raise CompilationError(f"Could not determine stop flag in rule text: {text!r}")

    cleaned = TRAILING_STOP_SENTENCE_RE.sub("", text).strip()
    return stop, cleaned


def _parse_outcome(outcome_text: str) -> RuleOutcome:
    """Extract decision, reason, and freeze from outcome clause."""
    # Decision
    decision: str | None = None
    if re.search(r"\bdecline\b", outcome_text, re.I):
        decision = "DECLINE"
    elif re.search(r"\bhold\b", outcome_text, re.I):
        decision = "HOLD"
    elif re.search(r"\bapprove\b", outcome_text, re.I):
        decision = "APPROVE"
    if decision is None:
        raise CompilationError(f"Could not determine decision from outcome: {outcome_text!r}")

    # Reason
    reason: str | None = None
    for pat, code in REASON_PATTERNS:
        if re.search(pat, outcome_text, re.I):
            reason = code
            break
    if reason is None:
        raise CompilationError(f"Could not determine reason code from outcome: {outcome_text!r}")

    # Freeze (only on DECLINE)
    freeze = False
    if decision == "DECLINE" and re.search(r"\bfreez(?:e|ing)\s+(?:the\s+)?account\b", outcome_text, re.I):
        freeze = True

    return RuleOutcome(decision=decision, reason=reason, freeze=freeze)


def _split_condition_and_outcome(text: str) -> tuple[str, str]:
    """
    Separate a rule (after stop-sentence removal) into (condition_text, outcome_text).
    Supports condition-first ("If ..., decline it ...") and outcome-first ("Decline it ... when ...").
    """
    stripped = text.strip().rstrip(".").strip()

    # Check if starts with outcome verb (outcome-first form)
    if re.match(r"^(?:approve|hold|decline|put\s+it\s+on\s+hold)\b", stripped, re.I):
        # Find the first condition introducer ("when", "if", "whenever", "provided that")
        m = re.search(r"\b(?:whenever|when|if|provided\s+that)\b", stripped, re.I)
        if not m:
            # Unconditional outcome (rare, e.g., empty all)
            return "all of an empty list of conditions are met, which is always true", stripped
        outcome_part = stripped[: m.start()].strip().rstrip(",;").strip()
        cond_part = stripped[m.end() :].strip()
        # Strip inline stop if it was attached at end of cond_part
        m_stop = INLINE_STOP_TAIL_RE.search(cond_part)
        if m_stop:
            outcome_part = outcome_part + " " + cond_part[m_stop.start() :]
            cond_part = cond_part[: m_stop.start()].strip()
        return cond_part, outcome_part

    # Condition-first form: find outcome clause starting with approve/hold/decline
    # Search for ", then <verb>" / ", <verb>" / "; <verb>" / ". <verb>" / " then <verb>"
    matches = list(
        re.finditer(
            r"(?:,\s*then\s+|,\s+|;\s+|\.\s+|\bthen\s+)(?=(?:approve|hold|decline|put\s+it\s+on\s+hold)\b)",
            stripped,
            re.I,
        )
    )
    if not matches:
        # Fallback: look for bare outcome verb near the end
        matches = list(re.finditer(r"\b(?=(?:approve|hold|decline)\s+(?:it|the\s+(?:event|transaction|payment))\b)", stripped, re.I))
    if not matches:
        raise CompilationError(f"Could not separate condition and outcome in: {text!r}")

    split_m = matches[-1]
    cond_part = stripped[: split_m.start()].strip()
    outcome_part = stripped[split_m.end() :].strip()

    # Strip leading "If" / "When" / "Whenever" / "In case"
    cond_part = re.sub(r"^(?:if|when|whenever|in\s+case(?:\s+that)?)\s+", "", cond_part, flags=re.I).strip()
    return cond_part, outcome_part


# ---------------------------------------------------------------------------
# Step 3: Phrase protection & value list extraction
# ---------------------------------------------------------------------------

def _parse_single_list_item(token: str, ctx: ParseContext) -> Any:
    """Parse a single literal value inside a list (for in / not_in / contains_any)."""
    t = token.strip().strip(".").strip()
    # Explicit type prefixes (§1.7)
    m_num = re.match(r"^(?:the\s+)?number\s+(-?\d+)$", t, re.I)
    if m_num:
        return int(m_num.group(1))
    m_str = re.match(r"^(?:the\s+)?string\s+__STR_(\d+)__$", t, re.I)
    if m_str:
        return ctx.strings[int(m_str.group(1))]
    m_bool = re.match(r"^(?:the\s+)?boolean\s+(true|false)$", t, re.I)
    if m_bool:
        return m_bool.group(1).lower() == "true"

    # Quoted string placeholder
    m_s = re.fullmatch(r"__STR_(\d+)__", t)
    if m_s:
        return ctx.strings[int(m_s.group(1))]

    # Integer
    if re.fullmatch(r"-?\d+", t):
        return int(t)

    # Boolean / null
    low = t.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low == "null":
        return None

    # Clean leading article ("a", "an", "the")
    low_no_art = re.sub(r"^(?:a|an|the)\s+", "", low).strip()

    # Published enum plain words
    if low_no_art in RAIL_WORDS:
        return RAIL_WORDS[low_no_art]
    if low_no_art in VERDICT_WORDS:
        return VERDICT_WORDS[low_no_art]
    for pat, val in AGE_BAND_PATTERNS:
        if re.search(pat, t, re.I):
            return val
    for word, val in ENTRY_MODE_WORDS:
        if low_no_art == word:
            return val
    for word, val in SEGMENT_WORDS:
        if low_no_art == word or low_no_art == f"{word} customer" or low_no_art == f"{word} customers":
            return val
    for word, val in EVENT_TYPE_WORDS:
        if low_no_art == word or low_no_art == f"{word}s":
            return val

    # Raw uppercase enum token if present
    return t


def _is_plausible_list_item(item: str) -> bool:
    """Return True if a candidate token looks like a list value rather than a new condition clause."""
    s = item.strip()
    if not s:
        return False
    if re.fullmatch(r"__STR_\d+__", s):
        return True
    if re.fullmatch(r"(?:the\s+)?(?:number\s+-?\d+|string\s+__STR_\d+__|boolean\s+(?:true|false))", s, re.I):
        return True
    if re.fullmatch(r"-?\d+|true|false|null", s, re.I):
        return True
    # Clause verbs or condition starters indicate we passed the end of the list!
    if re.search(
        r"\b(?:is|are|was|were|has|have|had|does|do|did|equals?|exceeds?|contains?|it['’]?s|"
        r"either|both|all\s+of|any\s+of|not\s+the\s+case|on\s+top\s+of|whose|which)\b",
        s,
        re.I,
    ):
        return False
    # Short enum phrase (at most 5 words)
    if len(s.split()) <= 5:
        return True
    return False


def _extract_value_lists(text: str, ctx: ParseContext) -> str:
    """
    Locate list expressions after 'is one of', 'is none of', 'contains any of'
    and replace the list payload with __LIST_i__ so commas/and/or inside value lists
    never interfere with boolean condition parsing.
    """
    # Empty list phrases first (§1.7)
    text = re.sub(
        r"\b(one|none)\s+of\s+an\s+empty\s+list(?:\s+of\s+values)?(?:\s*,?\s*which\s+is\s+(?:never|always)\s+true)?",
        lambda m: f"{m.group(1)} of __EMPTY_LIST__",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\bcontains\s+any\s+of\s+an\s+empty\s+list(?:\s+of\s+(?:strings|values|words))?(?:\s*,?\s*ignoring\s+case)?(?:\s*,?\s*which\s+is\s+(?:never|always)\s+true)?",
        "contains any of __EMPTY_LIST__",
        text,
        flags=re.I,
    )

    pattern = re.compile(
        r"(\b(?:is\s+(?:one|none|not\s+one)\s+of(?:\s+these)?|"
        r"contains\s+any\s+of(?:\s+these)?(?:\s*,?\s*ignoring\s+case)?)\s*:?\s*)",
        re.I,
    )

    result: list[str] = []
    pos = 0
    while True:
        m = pattern.search(text, pos)
        if not m:
            result.append(text[pos:])
            break

        # Skip if already replaced with __EMPTY_LIST__
        after = text[m.end() :]
        if after.startswith("__EMPTY_LIST__"):
            result.append(text[pos : m.end() + len("__EMPTY_LIST__")])
            pos = m.end() + len("__EMPTY_LIST__")
            continue

        result.append(text[pos : m.end()])
        # Greedily consume list items separated by ',', ', or', ', and', 'or', 'and'
        # stopping as soon as a separator is followed by a new clause instead of a value item.
        cur = m.end()
        items_raw: list[str] = []

        # Helper to match one item starting at cur (up to next delimiter)
        delim_re = re.compile(r"\s*(?:;\s*|,\s+(?:and|or)\s+|,\s+|\s+(?:and|or)\s+|\))")

        while cur < len(text):
            dm = delim_re.search(text, cur)
            if dm is None:
                cand = text[cur:].strip()
                if _is_plausible_list_item(cand):
                    items_raw.append(cand)
                    cur = len(text)
                break

            cand = text[cur : dm.start()].strip()
            if not _is_plausible_list_item(cand):
                break
            items_raw.append(cand)
            sep = dm.group(0)
            if sep.strip() == ";" or sep.strip() == ")":
                cur = dm.start()
                break

            # Peek ahead after separator to see if the next chunk is another list item or a new clause
            next_start = dm.end()
            next_dm = delim_re.search(text, next_start)
            next_cand = (
                text[next_start : next_dm.start()].strip()
                if next_dm is not None
                else text[next_start:].strip()
            )
            if _is_plausible_list_item(next_cand):
                cur = next_start
            else:
                cur = dm.start()
                break

        if items_raw:
            parsed_items = [_parse_single_list_item(it, ctx) for it in items_raw]
            idx = len(ctx.lists)
            ctx.lists.append(parsed_items)
            result.append(f"__LIST_{idx}__")
            pos = cur
        else:
            pos = m.end()

    return "".join(result)


def _protect_atomic_phrases(text: str, ctx: ParseContext) -> str:
    """Protect non-boolean 'and'/'or'/commas inside atomic English descriptions."""
    # First extract value lists for in/not_in/contains_any
    text = _extract_value_lists(text, ctx)

    # Protect parenthetical outgoing payment type lists (Night 0 & Rule Language §1.7)
    text = re.sub(
        r"\(\s*(?:a\s+)?transfers?\s*,\s*mfs\s+cash-?outs?\s*,\s*card\s+payments?\s*,?\s*(?:or|and)\s+bill\s+payments?\s*\)",
        " __OUTGOING_KINDS__ ",
        text,
        flags=re.I,
    )
    # Also unparenthesized outgoing payment type list
    text = re.sub(
        r"\b(?:a\s+)?transfers?\s*,\s*mfs\s+cash-?outs?\s*,\s*card\s+payments?\s*,?\s*(?:or|and)\s+bill\s+payments?\b",
        " __OUTGOING_KINDS__ ",
        text,
        flags=re.I,
    )

    # Protect parenthetical window/inclusion clarifications
    text = re.sub(
        r"\(\s*both\s+ends(?:\s+of\s+the\s+window)?\s+included\s*\)",
        " __BOTH_ENDS__ ",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\(\s*(?:including\s+(?:this|the\s+current)\s+(?:one|event|transfer|payment|cash-?out)|(?:this|the\s+current)\s+(?:one|event)\s+also\s+counts?)\s*\)",
        " __INC_CURRENT__ ",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\(\s*(?:excluding|not\s+counting)\s+(?:this|the\s+current)\s+(?:one|event)\s*\)",
        " __EXC_CURRENT__ ",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\(\s*ignoring\s+case\s*\)",
        " __IGNORING_CASE__ ",
        text,
        flags=re.I,
    )
    # Protect "(electricity, gas, ...)" or "(online or POS)" etc.
    text = re.sub(r"\(\s*online\s+or\s+pos\s*\)", " __ONLINE_OR_POS__ ", text, flags=re.I)

    # Protect multi-type feature event phrases
    text = re.sub(
        r"\b(?:transfers?\s+(?:or|and)\s+mfs\s+cash-?outs?|mfs\s+cash-?outs?\s+(?:or|and)\s+transfers?)\b",
        "__TR_OR_MFS__",
        text,
        flags=re.I,
    )
    text = re.sub(
        r"\b(?:transfers?\s+(?:or|and)\s+logins?|logins?\s+(?:or|and)\s+transfers?)\b",
        "__LOGIN_OR_TR__",
        text,
        flags=re.I,
    )

    # Protect comparison boundary phrases containing "or"
    text = re.sub(r"\bor\s+more\b", "__OR_MORE__", text, flags=re.I)
    text = re.sub(r"\bor\s+less\b", "__OR_LESS__", text, flags=re.I)
    text = re.sub(r"\bor\s+fewer\b", "__OR_FEWER__", text, flags=re.I)
    text = re.sub(r"\bor\s+older\b", "__OR_OLDER__", text, flags=re.I)
    text = re.sub(r"\bor\s+higher\b", "__OR_HIGHER__", text, flags=re.I)
    text = re.sub(r"\bor\s+lower\b", "__OR_LOWER__", text, flags=re.I)
    text = re.sub(r"\bor\s+greater\b", "__OR_GREATER__", text, flags=re.I)
    text = re.sub(r"\bor\s+smaller\b", "__OR_SMALLER__", text, flags=re.I)
    text = re.sub(r"\bor\s+equal(?:\s+to)?\b", "__OR_EQUAL__", text, flags=re.I)
    text = re.sub(r"\b(?:missing\s+or\s+null|null\s+or\s+missing|absent\s+or\s+null)\b", "__MISSING_OR_NULL__", text, flags=re.I)
    text = re.sub(r"\bcity\s+or\s+district\b", "city_or_district", text, flags=re.I)
    text = re.sub(r"\bwhich\s+is\s+never\s+true\b", "__WHICH_NEVER_TRUE__", text, flags=re.I)
    text = re.sub(r"\bwhich\s+is\s+always\s+true\b", "__WHICH_ALWAYS_TRUE__", text, flags=re.I)

    # Normalize conversational conjunction connectors (Night 0 §1.7)
    text = re.sub(
        r",?\s*\band\s+on\s+top\s+of\s+(?:both|all|that|those)(?:\s+of\s+(?:those|them))?\b",
        ", and ",
        text,
        flags=re.I,
    )
    text = re.sub(r",?\s*\band\s+in\s+addition\b", ", and ", text, flags=re.I)
    text = re.sub(r",?\s*\bas\s+well\s+as\b", ", and ", text, flags=re.I)

    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()
    return text


# ---------------------------------------------------------------------------
# Step 4: Recursive-descent boolean tree parser
# ---------------------------------------------------------------------------

ALL_HEADER_RE = re.compile(
    rf"^(?:(?:all|every(?:\s+one)?)\s+of\s+(?:these|the\s+following)(?:\s+\w+){{0,4}}"
    rf"|(?:these\s+)?{SPOKEN_COUNT_WORDS}\s+(?:things|conditions|checks|facts)(?:\s+(?:come\s+together|hold|are\s+true|are\s+met|apply))?)\s*:\s*",
    re.I,
)

ANY_HEADER_RE = re.compile(
    r"^(?:(?:any(?:\s+one)?|at\s+least\s+one|either(?:\s+one)?|one(?:\s+or\s+more)?)\s+of\s+(?:these|the\s+following)(?:\s+\w+){0,4})\s*:\s*",
    re.I,
)

NOT_PREFIX_RE = re.compile(
    r"^(?:it\s+is\s+not\s+the\s+case\s+that|it['’]s\s+not\s+the\s+case\s+that|not\s+the\s+case\s+that)\s+",
    re.I,
)


def _strip_outer_parens(text: str) -> str:
    """Remove matching outer parentheses only if they wrap the entire expression."""
    s = text.strip()
    while s.startswith("(") and s.endswith(")"):
        depth = 0
        wraps_all = True
        for i, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i < len(s) - 1:
                    wraps_all = False
                    break
        if wraps_all and depth == 0:
            s = s[1:-1].strip()
        else:
            break
    return s


def _find_top_level_splits(text: str, mode: str) -> list[str]:
    """
    Split `text` at depth-0 boolean separators while respecting:
      - parentheses (...)
      - `both ... and ...`
      - `either ... or ...`
      - colon-introduced groups (`all of these: ...`, `any of these: ...`)
    mode:
      - "semicolon": split on ';' at depth 0
      - "and": split on ', and ' or ' and ' at depth 0
      - "or": split on ', or ' or ' or ' at depth 0
      - "list_and": split on ', and ', ', ', ' and ' at depth 0 (inside `all of these: ...`)
      - "list_or": split on ', or ', ', ', ' or ' at depth 0 (inside `any of these: ...`)
    """
    n = len(text)
    paren_depth = 0
    # Stack of active paired constructs: "both" awaits "and", "either" awaits "or"
    pair_stack: list[str] = []
    # Track if we entered a nested colon group; terminated by ';' or closing ')'
    nested_colon_depth = 0

    parts: list[str] = []
    last = 0
    i = 0

    while i < n:
        ch = text[i]
        if ch == "(":
            paren_depth += 1
            i += 1
            continue
        if ch == ")":
            if paren_depth > 0:
                paren_depth -= 1
            if nested_colon_depth > 0 and paren_depth == 0:
                nested_colon_depth = 0
            i += 1
            continue

        # Check word boundaries
        at_word_start = (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_"))

        # Semicolon always resets nested colon groups at paren_depth == 0
        if ch == ";" and paren_depth == 0:
            if mode == "semicolon":
                parts.append(text[last:i].strip())
                last = i + 1
                nested_colon_depth = 0
                pair_stack.clear()
                i += 1
                continue
            else:
                nested_colon_depth = 0

        if at_word_start:
            rest = text[i:]
            # Detect `both ` (not "both ends")
            if re.match(r"both\b(?!\s+ends\b)(?!\s+of\b)", rest, re.I):
                pair_stack.append("both")
                i += 4
                continue
            # Detect `either ` (not "either of these:")
            if re.match(r"either\b(?!\s+(?:one\s+)?of\s+(?:these|the\s+following)\b)", rest, re.I):
                pair_stack.append("either")
                i += 6
                continue
            # Detect nested colon header inside this expression (not at pos 0)
            if i > 0:
                m_hdr = ALL_HEADER_RE.match(rest) or ANY_HEADER_RE.match(rest)
                if m_hdr:
                    nested_colon_depth += 1
                    i += m_hdr.end()
                    continue

        at_depth0 = paren_depth == 0 and len(pair_stack) == 0 and nested_colon_depth == 0

        # Handle pair stack closing (`and` closes `both`, `or` closes `either`)
        if paren_depth == 0 and pair_stack:
            rest = text[i:]
            top = pair_stack[-1]
            if top == "both" and at_word_start and re.match(r"and\b", rest, re.I):
                pair_stack.pop()
                i += 3
                continue
            if top == "either" and at_word_start and re.match(r"or\b", rest, re.I):
                pair_stack.pop()
                i += 2
                continue

        if at_depth0:
            rest = text[i:]
            if mode == "and":
                m = re.match(r",\s*and\b", rest, re.I)
                if not m and at_word_start:
                    m = re.match(r"and\b", rest, re.I)
                if m:
                    parts.append(text[last:i].strip())
                    last = i + m.end()
                    i = last
                    continue
            elif mode == "or":
                m = re.match(r",\s*or\b", rest, re.I)
                if not m and at_word_start:
                    m = re.match(r"or\b", rest, re.I)
                if m:
                    parts.append(text[last:i].strip())
                    last = i + m.end()
                    i = last
                    continue
            elif mode == "list_and":
                m = re.match(r",\s*and\b|,\s+", rest, re.I)
                if not m and at_word_start:
                    m = re.match(r"and\b", rest, re.I)
                if m:
                    parts.append(text[last:i].strip())
                    last = i + m.end()
                    i = last
                    continue
            elif mode == "list_or":
                m = re.match(r",\s*or\b|,\s+", rest, re.I)
                if not m and at_word_start:
                    m = re.match(r"or\b", rest, re.I)
                if m:
                    parts.append(text[last:i].strip())
                    last = i + m.end()
                    i = last
                    continue

        i += 1

    parts.append(text[last:].strip())
    return [p for p in parts if p]


def _split_paired_binary(text: str, opener: str, sep: str) -> tuple[str, str] | None:
    """
    If `text` starts with `opener` ('both' or 'either'), find the matching `sep` ('and' or 'or')
    at nesting depth 1 and return (left, right).
    """
    m_open = re.match(rf"^{opener}\s+", text, re.I)
    if not m_open:
        return None
    i = m_open.end()
    n = len(text)
    paren_depth = 0
    pair_stack: list[str] = [opener]

    while i < n:
        ch = text[i]
        if ch == "(":
            paren_depth += 1
            i += 1
            continue
        if ch == ")":
            if paren_depth > 0:
                paren_depth -= 1
            i += 1
            continue

        at_word_start = (i == 0 or not (text[i - 1].isalnum() or text[i - 1] == "_"))
        if paren_depth == 0 and at_word_start:
            rest = text[i:]
            if re.match(r"both\b(?!\s+ends\b)(?!\s+of\b)", rest, re.I):
                pair_stack.append("both")
                i += 4
                continue
            if re.match(r"either\b(?!\s+(?:one\s+)?of\s+(?:these|the\s+following)\b)", rest, re.I):
                pair_stack.append("either")
                i += 6
                continue
            if pair_stack[-1] == "both" and re.match(r"and\b", rest, re.I):
                if len(pair_stack) == 1 and opener == "both":
                    left = text[m_open.end() : i].strip().rstrip(",").strip()
                    right = text[i + 3 :].strip()
                    return left, right
                pair_stack.pop()
                i += 3
                continue
            if pair_stack[-1] == "either" and re.match(r"or\b", rest, re.I):
                if len(pair_stack) == 1 and opener == "either":
                    left = text[m_open.end() : i].strip().rstrip(",").strip()
                    right = text[i + 2 :].strip()
                    return left, right
                pair_stack.pop()
                i += 2
                continue
        i += 1
    return None


def _parse_condition(text: str, ctx: ParseContext) -> dict[str, Any]:
    """Recursively parse a protected condition string into a structured condition AST."""
    s = _strip_outer_parens(text.strip().rstrip(",;.").strip())
    # Strip optional numbered item prefix like "(1) " or "1. "
    s = re.sub(r"^(?:\(\d+\)|\d+[.)])\s+", "", s).strip()

    # 1. Empty condition group (§1.7)
    if re.search(r"\bempty\s+(?:list|group|set)\s+of\s+conditions\b", s, re.I):
        if re.search(r"\b(?:all|__WHICH_ALWAYS_TRUE__)\b", s, re.I):
            return {"all": []}
        return {"any": []}

    # 2. Check top-level semicolon split first (if not preceded by a colon header)
    if not ALL_HEADER_RE.match(s) and not ANY_HEADER_RE.match(s):
        semi_parts = _find_top_level_splits(s, "semicolon")
        if len(semi_parts) > 1:
            # Determine if joined by 'or' or 'and'
            last_part = semi_parts[-1]
            if re.match(r"^or\b", last_part, re.I):
                semi_parts[-1] = re.sub(r"^or\s+", "", last_part, flags=re.I)
                return {"any": [_parse_condition(p, ctx) for p in semi_parts]}
            semi_parts[-1] = re.sub(r"^and\s+", "", last_part, flags=re.I)
            return {"all": [_parse_condition(p, ctx) for p in semi_parts]}

    # 3. Check if top-level starts with `not` wrapping a colon group or paired group or full leaf
    m_not = NOT_PREFIX_RE.match(s)
    if m_not:
        inner = s[m_not.end() :].strip()
        # If `inner` starts with an explicit group header (all/any colon header, both, either, '('),
        # check if there's any top-level sibling after it; if not, `not` wraps the entire `inner`.
        if ALL_HEADER_RE.match(inner) or ANY_HEADER_RE.match(inner):
            return {"not": _parse_condition(inner, ctx)}

    # 4. Explicit colon group headers ("all of these: ...", "three things come together: ...", "any one of these: ...")
    m_all_hdr = ALL_HEADER_RE.match(s)
    if m_all_hdr:
        body = s[m_all_hdr.end() :].strip()
        semi = _find_top_level_splits(body, "semicolon")
        if len(semi) > 1:
            semi[-1] = re.sub(r"^(?:and|or)\s+", "", semi[-1], flags=re.I)
            return {"all": [_parse_condition(p, ctx) for p in semi]}
        items = _find_top_level_splits(body, "list_and")
        return {"all": [_parse_condition(p, ctx) for p in items]}

    m_any_hdr = ANY_HEADER_RE.match(s)
    if m_any_hdr:
        body = s[m_any_hdr.end() :].strip()
        semi = _find_top_level_splits(body, "semicolon")
        if len(semi) > 1:
            semi[-1] = re.sub(r"^(?:and|or)\s+", "", semi[-1], flags=re.I)
            return {"any": [_parse_condition(p, ctx) for p in semi]}
        items = _find_top_level_splits(body, "list_or")
        return {"any": [_parse_condition(p, ctx) for p in items]}

    # 5. Top-level flat `and` / `or` splits (respecting `both...and`, `either...or`, parens, nested headers)
    and_parts = _find_top_level_splits(s, "and")
    if len(and_parts) > 1:
        return {"all": [_parse_condition(p, ctx) for p in and_parts]}

    or_parts = _find_top_level_splits(s, "or")
    if len(or_parts) > 1:
        return {"any": [_parse_condition(p, ctx) for p in or_parts]}

    # 6. Negation over a single group (`both...and`, `either...or`, `(...)`) or single leaf
    if m_not:
        inner = s[m_not.end() :].strip()
        return {"not": _parse_condition(inner, ctx)}

    # 7. Paired binary `both X and Y` / `either X or Y`
    both_pair = _split_paired_binary(s, "both", "and")
    if both_pair is not None:
        return {"all": [_parse_condition(both_pair[0], ctx), _parse_condition(both_pair[1], ctx)]}

    either_pair = _split_paired_binary(s, "either", "or")
    if either_pair is not None:
        return {"any": [_parse_condition(either_pair[0], ctx), _parse_condition(either_pair[1], ctx)]}

    # 8. Leaf predicate
    return _parse_leaf(s, ctx)


# ---------------------------------------------------------------------------
# Step 5: Leaf predicate parser (all 49 features, 8 built-ins, 34 event fields)
# ---------------------------------------------------------------------------

def _extract_window_minutes(text: str) -> int | None:
    """Extract window duration W in minutes from phrases like 'in the 10 minutes before this one'."""
    m = re.search(
        r"\b(?:in|over|during|within)\s+(?:the\s+)?(?:last\s+|past\s+|previous\s+)?(\d+)\s+minutes?\b",
        text,
        re.I,
    )
    if m:
        return int(m.group(1))
    return None


def _strip_window_and_filter_clauses(text: str) -> str:
    """
    Remove window duration phrases ('in the 10 minutes before...') and embedded feature filter
    phrases ('whose amount is at least 10000', 'whose amount is at most 100', 'of 100 Taka or less')
    so numeric threshold extraction only sees the comparison value!
    """
    s = re.sub(
        r"\b(?:in|over|during|within)\s+(?:the\s+)?(?:last\s+|past\s+|previous\s+)?\d+\s+minutes?"
        r"(?:\s+before\s+this\s+(?:one|event|transaction|payment|transfer|cash-?out))?",
        " ",
        text,
        flags=re.I,
    )
    # Remove embedded filter clauses of f.dev_big_60m and f.small_card_10m
    s = re.sub(
        r"\bwhose\s+(?:event\.)?amount\s+is\s+(?:at\s+least\s+10000|10000\s*(?:taka\s*)?__OR_MORE__|at\s+most\s+100|100\s*(?:taka\s*)?__OR_LESS__)(?:\s*taka)?",
        " ",
        s,
        flags=re.I,
    )
    s = re.sub(
        r"\bof\s+(?:at\s+least\s+10000|10000\s*(?:taka\s*)?__OR_MORE__|at\s+most\s+100|100\s*(?:taka\s*)?__OR_LESS__)(?:\s*taka)?",
        " ",
        s,
        flags=re.I,
    )
    s = re.sub(
        r"\(\s*(?:at\s+most\s+100|100\s*(?:taka\s*)?__OR_LESS__|at\s+least\s+10000|10000\s*(?:taka\s*)?__OR_MORE__)(?:\s*taka)?\s*\)",
        " ",
        s,
        flags=re.I,
    )
    return re.sub(r"\s+", " ", s).strip()


def _detect_include_current(text: str) -> bool:
    if "__INC_CURRENT__" in text:
        return True
    if "__EXC_CURRENT__" in text:
        return False
    if re.search(
        r"\b(?:does\s+not\s+count|doesn['’]?t\s+count|not\s+counting|excluding\s+(?:this|the\s+current))\b",
        text,
        re.I,
    ):
        return False
    if re.search(
        r"\b(?:including\s+(?:this|the\s+current)\s+(?:one|event|transfer|payment|cash-?out|txn)"
        r"|(?:this|the\s+current)\s+(?:one|event|transfer|payment|cash-?out)\s+(?:also\s+counts?|counts?\s+too|included)"
        r"|counting\s+(?:this|the\s+current)\s+(?:one|event|transfer|payment)"
        r"|together\s+with\s+(?:this|the\s+current)\s+(?:one|event|transfer|payment)"
        r"|with\s+(?:this|the\s+current)\s+(?:one|event|transfer|payment)\s+included)\b",
        text,
        re.I,
    ):
        return True
    return False


def _extract_numeric_op_and_val(text: str) -> tuple[str, int] | None:
    """Extract numeric comparison operator and integer value from cleaned leaf text."""
    # gte: "X [units/ago] __OR_MORE__" or "at least X" or "no less than X" or "greater than or equal to X"
    unit_words = (
        r"(?:taka|minutes?|mins?|hours?|days?|times?|percent|%|ago|"
        r"outgoing|payments?|transfers?|card|bill|cash-?outs?|logins?|failed|"
        r"agents?|devices?|customers?|people|senders?|payers?|accounts?)"
    )
    m = re.search(
        rf"(-?\d+)(?:\s+{unit_words}){{0,4}}\s*(?:__OR_MORE__|__OR_HIGHER__|__OR_GREATER__)",
        text,
        re.I,
    )
    if m:
        return "gte", int(m.group(1))

    m = re.search(r"\b(?:at\s+least|no\s+less\s+than|greater\s+than\s+__OR_EQUAL__|more\s+than\s+__OR_EQUAL__)\s+(-?\d+)\b", text, re.I)
    if m:
        return "gte", int(m.group(1))

    # lte: "X [units/ago] __OR_LESS__" / "__OR_FEWER__" or "no more than X" or "at most X"
    m = re.search(
        rf"(-?\d+)(?:\s+{unit_words}){{0,4}}\s*(?:__OR_LESS__|__OR_FEWER__|__OR_LOWER__|__OR_SMALLER__)",
        text,
        re.I,
    )
    if m:
        return "lte", int(m.group(1))

    m = re.search(r"\b(?:no\s+more\s+than|at\s+most|less\s+than\s+__OR_EQUAL__|fewer\s+than\s+__OR_EQUAL__)\s+(-?\d+)\b", text, re.I)
    if m:
        return "lte", int(m.group(1))

    # gt: "more than X", "greater than X", "exceeds X", "higher than X", "longer than X"
    m = re.search(r"\b(?:strictly\s+)?(?:more\s+than|greater\s+than|exceeds?|higher\s+than|longer\s+than)\s+(-?\d+)\b", text, re.I)
    if m:
        return "gt", int(m.group(1))

    # lt: "less than X", "fewer than X", "smaller than X", "lower than X", "shorter than X"
    m = re.search(r"\b(?:strictly\s+)?(?:less\s+than|fewer\s+than|smaller\s+than|lower\s+than|shorter\s+than)\s+(-?\d+)\b", text, re.I)
    if m:
        return "lt", int(m.group(1))

    # neq with integer
    m = re.search(r"\b(?:is\s+not\s+equal\s+to|does\s+not\s+equal|is\s+something\s+other\s+than|is\s+other\s+than|is\s+not)\s+(?:the\s+number\s+)?(-?\d+)\b", text, re.I)
    if m:
        return "neq", int(m.group(1))

    # eq with integer
    m = re.search(r"\b(?:is\s+equal\s+to|equals?|is|was|of|exact(?:ly)?)\s+(?:the\s+number\s+)?(-?\d+)\b", text, re.I)
    if m:
        return "eq", int(m.group(1))

    return None


def _extract_explicit_typed_or_list_op(text: str, ctx: ParseContext) -> tuple[str, Any] | None:
    """Extract is_missing, contains_any, not_in, in, or explicit typed eq/neq."""
    # 1. is_missing
    if "__MISSING_OR_NULL__" in text or re.search(r"\bis\s+(?:missing|absent|null)\b(?!\s+(?:or|and)\b)", text, re.I):
        return "is_missing", None

    # 2. contains_any
    m = re.search(r"\bcontains\s+any\s+of(?:\s+these)?(?:\s*,?\s*ignoring\s+case)?\s*:?\s*(__LIST_(\d+)__|__EMPTY_LIST__)", text, re.I)
    if m:
        if m.group(1) == "__EMPTY_LIST__":
            return "contains_any", []
        return "contains_any", ctx.lists[int(m.group(2))]

    # 3. not_in
    m = re.search(r"\b(?:none|not\s+one)\s+of(?:\s+these)?\s*:?\s*(__LIST_(\d+)__|__EMPTY_LIST__)", text, re.I)
    if m:
        if m.group(1) == "__EMPTY_LIST__":
            return "not_in", []
        return "not_in", ctx.lists[int(m.group(2))]

    # 4. in
    m = re.search(r"\bone\s+of(?:\s+these)?\s*:?\s*(__LIST_(\d+)__|__EMPTY_LIST__)", text, re.I)
    if m:
        if m.group(1) == "__EMPTY_LIST__":
            return "in", []
        return "in", ctx.lists[int(m.group(2))]

    # 5. Explicit typed comparison (Rule Language §1.7: "the number 1", "the string __STR_0__", "true"/"false")
    m = re.search(
        r"\b(is\s+not\s+equal\s+to|does\s+not\s+equal|is\s+something\s+other\s+than|is\s+other\s+than|is\s+equal\s+to|equals?|is\s+not|is)\s+"
        r"(?:(the\s+number\s+(-?\d+))|(the\s+string\s+__STR_(\d+)__)|(the\s+boolean\s+(true|false))|(__STR_(\d+)__)|\b(true|false|null)\b)",
        text,
        re.I,
    )
    if m:
        op_phrase = m.group(1).lower()
        op = "neq" if ("not" in op_phrase or "other than" in op_phrase) else "eq"
        if m.group(3) is not None:
            return op, int(m.group(3))
        if m.group(5) is not None:
            return op, ctx.strings[int(m.group(5))]
        if m.group(7) is not None:
            return op, m.group(7).lower() == "true"
        if m.group(9) is not None:
            return op, ctx.strings[int(m.group(9))]
        if m.group(10) is not None:
            tok = m.group(10).lower()
            if tok == "true":
                return op, True
            if tok == "false":
                return op, False
            return op, None

    return None


def _resolve_feature_keyword(text: str) -> str | None:
    """
    Match a leaf clause to one of the 49 published f.* features (or counterparty.mins_since_beneficiary_add).
    Returns "__unknown__" if the clause describes a historical feature whose window or definition
    is NOT in the official Keyword Table (Rule Language §1.6 item 5).
    Returns None if the clause does not describe a historical feature.
    """
    low = text.lower()
    window = _extract_window_minutes(text)
    inc_cur = _detect_include_current(text)

    # ---- A. "Latest earlier" value features (unwindowed — check BEFORE mins_since!) ----
    is_latest = bool(re.search(r"\b(?:latest|last|most\s+recent|previous|earlier)\b", low))
    if is_latest and window is None:
        if "memo" in low:
            if "__tr_or_mfs__" in low or "cash-out" in low or "cashout" in low or "outgoing" in low:
                return "f.last_out_memo"
            return "f.last_memo"
        if ("reset" in low or "password" in low) and "method" in low:
            return "f.last_reset_method"
        if "new device" in low or "new_device" in low:
            return "f.new_device"

    # ---- B. "Minutes since" features (unwindowed) ----
    is_mins_since = bool(
        re.search(
            r"\b(?:minutes?\s+ago|minutes?\s+(?:have\s+|had\s+)?(?:passed\s+)?since|minutes?\s+since|"
            r"time\s+since|how\s+long\s+since|latest\s+(?:earlier\s+)?(?:sim\s+swap|device\s+change|password\s+reset|failed\s+login|login|outgoing|beneficiary))\b",
            low,
        )
    )
    if is_mins_since and window is None:
        if "sim swap" in low or "sim was swapped" in low or "sim card was replaced" in low:
            return "f.mins_since_sim_swap"
        if "beneficiary" in low or "added this payee" in low or "added the payee" in low or "saved this payee" in low:
            return "counterparty.mins_since_beneficiary_add"
        if "device change" in low or "changed device" in low or "moved the account from an old device" in low:
            return "f.mins_since_device_change"
        if "password reset" in low or "password was reset" in low or "reset their password" in low or "reset the password" in low:
            if "method" not in low:
                return "f.mins_since_reset"
        if "failed" in low and ("log in" in low or "login" in low):
            return "f.mins_since_fail"
        if "log in" in low or "logged in" in low or "login" in low:
            return "f.mins_since_login"
        if "__outgoing_kinds__" in low or "outgoing payment" in low or "outgoing transaction" in low:
            return "f.mins_since_out"

    # Also catch phrasings like "SIM was swapped 60 minutes ago or less" or "device was changed 30 minutes ago or less"
    if window is None:
        if re.search(r"\bsim\b.*\bswapped\b|\bsim\s+swap\b", low) and "minute" in low:
            return "f.mins_since_sim_swap"
        if re.search(r"\b(?:beneficiary|added\s+(?:this|the)\s+payee)\b", low) and "minute" in low:
            return "counterparty.mins_since_beneficiary_add"
        if re.search(r"\bdevice\b.*\bchang|\bdevice\s+change\b", low) and "minute" in low:
            return "f.mins_since_device_change"
        if re.search(r"\bpassword\b.*\breset\b", low) and "minute" in low:
            return "f.mins_since_reset"
        if re.search(r"\bfailed\b.*\blog\s*in\b|\blogin\b.*\bfailed\b", low) and "minute" in low:
            return "f.mins_since_fail"
        if re.search(r"\bsuccessful\w*\s+log\s*in\b|\blogged\s+in\b", low) and "minute" in low:
            return "f.mins_since_login"
        if ("__outgoing_kinds__" in low or "outgoing payment" in low) and "minute" in low and not re.search(r"\b(?:count|number|sum|total|made|sent|at\s+least\s+\d+\s+outgoing)\b", low):
            return "f.mins_since_out"

    # ---- C. Windowed features ----
    if window is not None:
        cleaned_for_kind = _strip_window_and_filter_clauses(text).lower()
        is_distinct = bool(re.search(r"\b(?:different|distinct|unique)\b", low))
        is_max = bool(re.search(r"\b(?:largest|maximum|max|highest|biggest)\b", low))
        is_sum = bool(
            re.search(r"\b(?:sum|total|combined)\b", low)
            or (
                not is_max
                and not is_distinct
                and bool(re.search(r"\b-?\d+\s*taka\b|\bamount\b", cleaned_for_kind))
            )
        )

        # C1. Distinct features
        if is_distinct:
            if re.search(r"\b(?:different|distinct|unique)\s+(?:values?\s+of\s+)?(?:mfs\s+)?(?:event\.)?agent", low) or "agent" in low:
                return "f.agents_90m" if window == 90 else "__unknown__"
            if re.search(r"\b(?:different|distinct|unique)\s+(?:values?\s+of\s+)?(?:event\.)?device", low):
                return "f.devices_60m" if window == 60 else "__unknown__"
            if re.search(r"\b(?:different|distinct|unique)\s+(?:values?\s+of\s+)?(?:event\.)?(?:customer|people|person)", low):
                return "f.dev_people_60m" if window == 60 else "__unknown__"
            if ("customer" in low or "people" in low or "person" in low) and "same device" in low:
                return "f.dev_people_60m" if window == 60 else "__unknown__"
            if "device" in low and ("same customer" in low or "login" in low):
                return "f.devices_60m" if window == 60 else "__unknown__"
            if ("account" in low or "sender" in low or "payer" in low) and ("payee" in low or "counterparty" in low or "transfer" in low):
                if window == 15:
                    return "f.senders_15m"
                if window == 30:
                    return "f.cp_senders_30m"
                if window == 60:
                    return "f.senders_to_cp_60m" if inc_cur else "f.payers_60m"
                return "__unknown__"
            return "__unknown__"

        # C2. Max features
        if is_max:
            if "card" in low:
                if window == 120:
                    return "f.card_max_120m"
                if window == 30:
                    return "f.card_max_30m"
                return "__unknown__"
            if "cash-out" in low or "cashout" in low or "mfs" in low:
                return "f.cash_max_45m" if window == 45 else "__unknown__"
            if "transfer" in low:
                return "f.tr_max_60m" if window == 60 else "__unknown__"
            return "__unknown__"

        # C3. Sum features
        if is_sum:
            if "__login_or_tr__" in low:
                return "f.cust_amt_60m" if window == 60 else "__unknown__"
            if "transfer" in low and ("never paid" in low or "new payee" in low or "first_seen" in low or "__missing_or_null__" in low):
                return "f.out_new_sum_90m" if window == 90 else "__unknown__"
            if "__outgoing_kinds__" in low or "outgoing" in low:
                if window == 30 and inc_cur:
                    return "f.out_sum_30m_inc"
                if window in (15, 30, 60, 90) and not inc_cur:
                    return f"f.out_sum_{window}m"
                return "__unknown__"
            return "__unknown__"

        # C4. Count features
        # Outgoing payments (always said with their four kinds per §1.7)
        if "__outgoing_kinds__" in low or "outgoing payment" in low or "outgoing transaction" in low:
            if window == 60:
                return "f.out_cnt_60m"
            if window in (10, 15, 20, 25, 30):
                return f"f.out_count_{window}m"
            return "__unknown__"

        # Failed logins
        if ("fail" in low) and ("log in" in low or "login" in low):
            if re.search(r"\b(?:same|this|the)\s+device\b|\bdevice\s+has\b", low):
                return "f.dev_fail_30m" if window == 30 else "__unknown__"
            if window == 25:
                return "f.failed_25m"
            if window in (20, 30, 45, 60):
                return f"f.failed_logins_{window}m"
            return "__unknown__"

        # Big transfers / MFS cash-outs on same device (>= 10000)
        if "__tr_or_mfs__" in low and (
            re.search(r"\bat\s+least\s+10000\b|\b10000\s*(?:taka\s*)?__or_more__\b", low)
            or "device" in low
        ):
            return "f.dev_big_60m" if window == 60 else "__unknown__"

        # Small card payments (<= 100)
        if "card" in low and (
            "small" in low
            or bool(re.search(r"\bat\s+most\s+100\b|\b100\s*(?:taka\s*)?__or_less__\b|\bno\s+more\s+than\s+100\b", low))
        ):
            return "f.small_card_10m" if window == 10 else "__unknown__"

        # Card payments count
        if "card" in low:
            if window == 5:
                return "f.card_cnt_5m"
            if window == 10:
                return "f.card_count_10m"
            if window == 15:
                return "f.card_txn_15m"
            if window == 30:
                return "f.card_30m"
            return "__unknown__"

        # Bill payments count
        if "bill" in low:
            return "f.bills_20m" if window == 20 else "__unknown__"

        # MFS cash-outs count
        if "cash-out" in low or "cashout" in low or "mfs" in low:
            if "customer" in low and "account" not in low:
                return "f.cash_count_60m" if window == 60 else "__unknown__"
            if "account" in low and "customer" not in low:
                return "f.cashouts_10m" if window == 10 else "__unknown__"
            if window == 60:
                return "f.cash_count_60m"
            if window == 10:
                return "f.cashouts_10m"
            return "__unknown__"

        # Any other windowed count/metric is undefined in the Keyword Table
        return "__unknown__"

    return None


def _resolve_non_feature_fact(text: str) -> str | None:
    """Resolve built-in facts (8) and event.* fields (34) from leaf text."""
    low = text.lower()

    # ---- Built-in facts (Rule Language §2) ----
    # 1. txn.amount_pct_of_monthly_avg
    if ("percent" in low or "%" in low) and "monthly" in low:
        return "txn.amount_pct_of_monthly_avg"
    if "monthly average" in low and ("percentage" in low or "percent" in low or "ratio" in low or "of the" in low):
        return "txn.amount_pct_of_monthly_avg"

    # 2. counterparty.first_seen_days
    if ("first paid" in low or "first seen" in low) and "days" in low:
        return "counterparty.first_seen_days"

    # 3. counterparty.confirmed_fraud
    if "confirmed" in low and ("fraud" in low or "fraudster" in low):
        return "counterparty.confirmed_fraud"
    if "fraudster" in low and ("payee" in low or "counterparty" in low or "analyst" in low):
        return "counterparty.confirmed_fraud"

    # 4. counterparty.is_new
    if re.search(
        r"\b(?:payee\s+is\s+new|whether\s+the\s+payee\s+is\s+new|new\s+payee|"
        r"never\s+paid\s+(?:this\s+payee\s+)?before|payee\s+(?:they|this\s+customer|the\s+customer)\s+(?:have|has)\s+never\s+paid\s+before|"
        r"first\s+time\s+(?:this\s+customer\s+is\s+)?paying)\b",
        low,
    ):
        return "counterparty.is_new"

    # 5. txn.geo_is_home (must check before event.geo / event.customer.home_geo)
    if re.search(
        r"\b(?:away\s+from\s+(?:their\s+|the\s+customer['’]?s\s+)?home|"
        r"outside\s+(?:their\s+|the\s+customer['’]?s\s+)?home|"
        r"matches?\s+(?:their\s+|the\s+customer['’]?s\s+)?(?:home|usual)|"
        r"in\s+(?:their\s+|the\s+customer['’]?s\s+)?home\s+(?:city|district|city_or_district|location|geo)|"
        r"from\s+(?:their\s+|the\s+customer['’]?s\s+)?home\s+(?:city|district|city_or_district|location|geo)|"
        r"same\s+as\s+(?:their\s+|the\s+customer['’]?s\s+)?(?:home|usual)|"
        r"different\s+from\s+(?:their\s+|the\s+customer['’]?s\s+)?(?:home|usual)|"
        r"is\s+(?:not\s+)?(?:their\s+|the\s+customer['’]?s\s+)?(?:home|usual)\s+(?:city|district|city_or_district|location|geo)|"
        r"whether\s+(?:the\s+)?(?:event|transaction|geo|location).*home)\b",
        low,
    ):
        return "txn.geo_is_home"

    # 6. txn.hour
    if re.search(r"\b(?:hour\s+of\s+(?:the\s+)?day|dhaka\s+(?:clock\s+)?hour|clock\s+in\s+dhaka|(?:transaction|event)\s+hour|\bthe\s+hour\b)\b", low):
        return "txn.hour"

    # 7. account.balance
    if re.search(r"\b(?:available\s+balance|account['’]?s?\s+balance|could\s+still\s+spend|balance\s+(?:just\s+)?before)\b|\bthe\s+balance\b", low):
        return "account.balance"

    # ---- Event fields: event.* (Rule Language §2) ----
    # Customer fields
    if "segment" in low:
        return "event.customer.segment"
    if "age band" in low or "age group" in low or "aged" in low:
        return "event.customer.age_band"
    if "account age" in low or "account was opened" in low or "days old" in low:
        return "event.customer.account_age_days"
    if "last active" in low or "inactive" in low or "days since" in low and "active" in low or "silent for" in low or "dormant for" in low:
        return "event.customer.last_active_days"
    if "average monthly outgoing" in low or "monthly average outgoing" in low or "avg monthly" in low:
        return "event.customer.avg_monthly_out"
    if "home city" in low or "home district" in low or "home city_or_district" in low or "usual city" in low or "usual district" in low or "usual city_or_district" in low or "home geo" in low:
        return "event.customer.home_geo"

    # Merchant fields
    if "merchant" in low:
        if "category" in low or "sells" in low:
            return "event.merchant.category"
        if "country" in low:
            return "event.merchant.country"
        return "event.merchant.id"

    # Counterparty fields
    if "payee" in low or "counterparty" in low:
        if "first paid" in low or "first seen" in low or "date" in low:
            return "event.counterparty.first_seen"
        if "bank" in low:
            return "event.counterparty.bank"
        if "name" in low:
            return "event.counterparty.name"
        if "account" in low:
            return "event.counterparty.account_id"

    # Beneficiary fields
    if "beneficiary" in low or "saved payee" in low:
        if "bank" in low:
            return "event.beneficiary.bank"
        if "name" in low:
            return "event.beneficiary.name"
        return "event.beneficiary.account_id"

    # Specific event fields
    if "memo" in low or "free text" in low:
        return "event.memo"
    if "rail" in low:
        return "event.rail"
    if "entry mode" in low or "how the card was used" in low or "__online_or_pos__" in low:
        return "event.entry_mode"
    if "biller" in low or "kind of bill" in low or "bill category" in low or "type of bill" in low:
        return "event.biller_category"
    if "source country" in low or ("remittance" in low and ("country" in low or "came from" in low)):
        return "event.source_country"
    if "who paid the salary" in low or "salary source" in low or "employer" in low:
        return "event.source"
    if "agent" in low:
        return "event.agent_id"
    if "card id" in low or "card used" in low or "the card is" in low:
        return "event.card_id"
    if "old device" in low or "device before" in low:
        return "event.old_device_id"
    if "new device" in low or "device after" in low:
        return "event.new_device_id"
    if "device" in low:
        return "event.device_id"
    if "reset method" in low or "how the password was reset" in low or "method" in low:
        return "event.method"
    if "verdict" in low:
        return "event.verdict"
    if "ref_seq" in low or "earlier event the verdict is about" in low:
        return "event.ref_seq"
    if "login" in low and ("worked" in low or "succeeded" in low or "failed" in low or "success" in low):
        return "event.success"
    if "amount" in low or re.search(r"\b\d+\s*taka\b", low):
        return "event.amount"
    if "event type" in low or "type of event" in low or "kind of event" in low:
        return "event.type"
    if re.search(r"\b(?:where\s+this\s+event\s+was\s+made|location|city_or_district|city|district|geo)\b", low):
        return "event.geo"
    if "customer id" in low or re.search(r"\bthe\s+customer\s+is\s+__str_\d+__\b", low):
        return "event.customer.id"
    if "account id" in low or re.search(r"\b(?:the\s+)?(?:source\s+)?account\s+is\s+__str_\d+__\b", low):
        return "event.account_id"

    return None


def _try_implicit_enum_or_bool_leaf(text: str) -> dict[str, Any] | None:
    """
    Handle natural plain-word enum/boolean leaves that do NOT use explicit 'equals' or numbers,
    such as:
      - "it's a transfer to a payee they have never paid before"
      - "sent by RTGS" / "it's an internal transfer"
      - "elderly customer" / "the customer is a student"
      - "aged 60 or more" / "in the 26-35 age band"
      - "made online" / "at a point of sale"
      - "it's a transfer" / "it's a card payment"
      - "the payee is a confirmed fraudster"
      - "made outside the customer's home city"
    """
    low = text.lower()
    is_neg = bool(re.search(r"\b(?:is\s+not|was\s+not|not\s+from|outside|away\s+from|different\s+from|other\s+than)\b", low))

    # 1. counterparty.is_new
    if re.search(
        r"\b(?:never\s+paid\s+(?:this\s+payee\s+)?before|payee\s+(?:they|this\s+customer|the\s+customer)\s+(?:have|has)\s+never\s+paid\s+before|"
        r"(?:is\s+)?a\s+new\s+payee|payee\s+is\s+new)\b",
        low,
    ):
        val = False if re.search(r"\bnot\s+a\s+new\s+payee|\bpayee\s+is\s+not\s+new\b", low) else True
        return {"fact": "counterparty.is_new", "op": "eq", "value": val}

    # 2. counterparty.confirmed_fraud
    if re.search(r"\bconfirmed\b.*\bfraud|\bfraudster\b", low):
        val = False if re.search(r"\bnot\s+(?:a\s+)?confirmed|\bnot\s+confirmed\b", low) else True
        return {"fact": "counterparty.confirmed_fraud", "op": "eq", "value": val}

    # 3. txn.geo_is_home
    if re.search(r"\b(?:home|usual)\s+(?:city|district|city_or_district|location|geo)\b|\baway\s+from\s+home\b", low) and "__STR_" not in text:
        val = False if is_neg else True
        return {"fact": "txn.geo_is_home", "op": "eq", "value": val}

    # 4. Age band plain words ("aged 60 or more", "aged 18-25")
    for pat, band in AGE_BAND_PATTERNS:
        if re.search(pat, text, re.I):
            op = "neq" if re.search(r"\b(?:not|other\s+than)\b", low) else "eq"
            return {"fact": "event.customer.age_band", "op": op, "value": band}

    # 5. Rail plain words ("sent by RTGS", "over NPSB", "internal transfer", "via BEFTN")
    for rw, rval in RAIL_WORDS.items():
        if re.search(rf"\b{rw}\b", low):
            op = "neq" if re.search(r"\b(?:not\s+(?:sent\s+by|over|via|an?\s+)|other\s+than)\b", low) else "eq"
            return {"fact": "event.rail", "op": op, "value": rval}

    # 6. Entry mode plain words ("made online", "online card payment", "at a point of sale", "POS")
    for ew, eval_ in ENTRY_MODE_WORDS:
        if re.search(rf"\b{re.escape(ew)}\b", low):
            op = "neq" if re.search(r"\b(?:not|other\s+than)\b", low) else "eq"
            return {"fact": "event.entry_mode", "op": op, "value": eval_}

    # 7. Customer segment plain words ("elderly customer", "student", "salaried", "expat family", "business", "general")
    for sw, sval in SEGMENT_WORDS:
        if re.search(rf"\b{re.escape(sw)}\b", low) and ("customer" in low or "segment" in low or re.search(rf"\bis\s+(?:a|an)?\s*{re.escape(sw)}\b", low)):
            op = "neq" if re.search(r"\b(?:not|other\s+than)\b", low) else "eq"
            return {"fact": "event.customer.segment", "op": op, "value": sval}

    # 8. Login success plain words
    if "login" in low or "log in" in low:
        if "failed" in low:
            return {"fact": "event.success", "op": "eq", "value": False}
        if "succeeded" in low or "worked" in low:
            return {"fact": "event.success", "op": "eq", "value": True}

    # 9. Event type plain words ("it's a transfer", "the event is a card payment", "it's an MFS cash-out")
    for tw, tval in EVENT_TYPE_WORDS:
        if re.search(rf"\b(?:it['’]?s|it\s+is|this\s+(?:event\s+)?is|the\s+event\s+is)\s+(?:not\s+)?(?:an?\s+)?{re.escape(tw)}\b", low):
            op = "neq" if re.search(r"\bnot\b", low) else "eq"
            return {"fact": "event.type", "op": op, "value": tval}

    return None


def _parse_leaf(text: str, ctx: ParseContext) -> dict[str, Any]:
    """Parse a single atomic condition clause into {'fact': ..., 'op': ..., 'value': ...}."""
    s = text.strip().rstrip(",;.").strip()

    # Step A: Check explicit typed/list/is_missing operator FIRST
    explicit_op = _extract_explicit_typed_or_list_op(s, ctx)

    # Step B: Check if this leaf references a historical feature
    feat = _resolve_feature_keyword(s)
    if feat is not None:
        if explicit_op is not None:
            op, val = explicit_op
            return {"fact": feat, "op": op, "value": val}
        cleaned = _strip_window_and_filter_clauses(s)
        num_op = _extract_numeric_op_and_val(cleaned)
        if num_op is not None:
            op, val = num_op
            return {"fact": feat, "op": op, "value": val}
        # Special phrasing: "the customer has swapped their SIM" without number? Unlikely per §1.7,
        # but fail cleanly if no operator can be parsed.
        raise CompilationError(f"Could not extract operator/value for feature {feat} in: {s!r}")

    # Step C: Check explicit operator/value with a non-feature fact (built-in or event.*)
    if explicit_op is not None:
        op, val = explicit_op
        fact = _resolve_non_feature_fact(s)
        if fact is None:
            # Rule Language §1.6 item 5: unknown fact mentioned on purpose counts as missing
            fact = "__unknown__"
        return {"fact": fact, "op": op, "value": val}

    # Step D: Check implicit plain-word enum / boolean leaf BEFORE numeric extraction
    # (critical so "aged 60 or more" maps to age_band == "60+", not numeric gte 60!)
    implicit = _try_implicit_enum_or_bool_leaf(s)
    if implicit is not None:
        return implicit

    # Step E: Check numeric comparison on a non-feature fact (built-in, event.*, or unknown fact)
    num_op = _extract_numeric_op_and_val(s)
    if num_op is not None:
        op, val = num_op
        fact = _resolve_non_feature_fact(s)
        if fact is None:
            # Unknown numeric fact (e.g. "risk score is 80 or more") -> missing fact (§1.6 item 5)
            fact = "__unknown__"
        return {"fact": fact, "op": op, "value": val}

    # Step F: Last chance: if a quoted string appears with a fact (e.g. 'merchant country "BD"')
    m_str = re.search(r"__STR_(\d+)__", s)
    if m_str:
        fact = _resolve_non_feature_fact(s) or "__unknown__"
        op = "neq" if re.search(r"\b(?:not|other\s+than)\b", s, re.I) else "eq"
        return {"fact": fact, "op": op, "value": ctx.strings[int(m_str.group(1))]}

    raise CompilationError(f"Could not parse leaf condition: {s!r}")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def parse_english_rule(text: str) -> tuple[dict[str, Any], RuleOutcome, bool]:
    """
    Parse one English rule text into (when_condition, outcome, stop_flag).
    Raises CompilationError if the text cannot be safely parsed.
    """
    if not isinstance(text, str) or not text.strip():
        raise CompilationError("Rule text must be a non-empty string")

    masked, strings = _mask_quotes(text.strip())
    ctx = ParseContext(strings=strings, lists=[])

    # 1. Extract stop flag and remove standalone trailing stop sentence
    stop_flag, without_stop_sentence = _extract_stop_flag(masked)

    # 2. Split condition clause and outcome clause
    cond_raw, outcome_raw = _split_condition_and_outcome(without_stop_sentence)

    # 3. Parse outcome (decision, reason, freeze)
    outcome = _parse_outcome(outcome_raw)

    # 4. Protect atomic phrases & value lists in condition
    cond_protected = _protect_atomic_phrases(cond_raw, ctx)

    # 5. Parse boolean condition tree
    when_ast = _parse_condition(cond_protected, ctx)

    return when_ast, outcome, stop_flag

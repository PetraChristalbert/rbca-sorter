"""Exam classification and naming engine for RB C-File Organizer.

Ports the naming section (lines 664-1023) of RB C-File Organizer.bat with
exact behavioral parity against NamingRules.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from rb_organizer.models import DocRule, LabelResult, NamingRules
from rb_organizer.rules import has_any_loose, match_doc_rule, squeeze_whitespace

__all__ = [
    "BOILERPLATE",
    "BODY_PARTS",
    "CPRS_PREFIXES",
    "DBQ_PHRASE",
    "MO_MINOR_WORDS",
    "PROSE_MARKERS",
    "complete_label",
    "find_dbq_body",
    "get_body_parts",
    "get_clean_conditions",
    "get_clean_one_condition",
    "get_clean_title",
    "get_condition_case",
    "get_exam_label",
    "get_first_lines",
    "get_mo_conditions",
    "get_simple_rule_result",
    "get_standard_dbq_label",
    "has_any_loose",
    "new_mo_result",
    "new_result",
    "test_cprs_line",
    "test_dbq_header_line",
    "test_has_opinion_fields",
    "test_looks_like_mo",
    "test_mo_title",
    "test_standalone_dbq_header",
]

DBQ_PHRASE = "DISABILITY BENEFITS QUESTIONNAIRE"

PROSE_MARKERS: tuple[str, ...] = (
    "COMPLETE THE",
    "COMPLETE VA",
    "COMPLETE A",
    "OF THE DISABILITY",
    "USING THE DISABILITY",
)

BOILERPLATE: tuple[str, ...] = (
    "DEPARTMENT OF VETERANS AFFAIRS",
    "INTERNAL VETERANS AFFAIRS USE",
    "INTERNAL VETERAN AFFAIRS USE",
    "INTERNAL VA USE",
    "DISABILITY BENEFITS QUESTIONNAIRE",
    "DISABILITY BENEFITS QUESTIONNAIRES",
)

CPRS_PREFIXES: tuple[str, ...] = (
    "LOCAL TITLE:",
    "STANDARD TITLE:",
    "DATE OF NOTE:",
    "ENTRY DATE:",
    "AUTHOR:",
    "URGENCY:",
    "STATUS:",
    "COSIGNER:",
    "EXAM DATE:",
    "INSTITUTION:",
    "DIVISION:",
)

MO_MINOR_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "as",
        "at",
        "by",
        "for",
        "in",
        "of",
        "on",
        "or",
        "the",
        "to",
        "vs",
    }
)

BODY_PARTS: tuple[str, ...] = (
    "thoracolumbar spine",
    "lumbosacral spine",
    "lumbar spine",
    "cervical spine",
    "thoracic spine",
    "ankles?",
    "knees?",
    "hips?",
    "shoulders?",
    "elbows?",
    "wrists?",
    "hands?",
    "fingers?",
    "feet",
    "foot",
    "toes?",
    "heels?",
    "chest",
    "pelvis",
    "femur",
    "tibia",
    "fibula",
    "humerus",
    "forearm",
    "skull",
    "sinuses",
    "abdomen",
    "ribs",
    "spine",
)

_LINE_SPLIT_RE = re.compile(r"\r?\n")
_HAS_LOWER_RE = re.compile(r"[a-z]")
_WORD_SPLIT_RE = re.compile(r"([A-Za-z][A-Za-z']*)")
_STARTS_ALPHA_RE = re.compile(r"^[A-Za-z]")
_ALL_UPPER_RE = re.compile(r"^[A-Z]+$")

_MO_FOOTER_RE = re.compile(
    r"^(?:Claimant Name\s*:|Contractor:|For Internal VA Use|"
    r"Medical Opinion Disability Benefits Questionnaire|"
    r"MEDICAL OPINION$|DISABILITY BENEFITS QUESTIONNAIRE$|"
    r"Updated on:|Page \d+|of \d+$|Name:|DOB:|SSN:|\*\d+\*$|\S*\d{4} Optum)",
    re.IGNORECASE,
)

_MO_GENERIC_RE = re.compile(
    r"\b(?:conditions?|disorders?|problems?|issues?|diseases?)\s*$",
    re.IGNORECASE,
)

_MO_QUESTION_WORDS_RE = re.compile(
    r"medical records|currently diagnosed|toxic exposure|in[- ]service|"
    r"at least as likely|disability pattern|\bsupport\b",
    re.IGNORECASE,
)

_LEADING_LETTER_ITEM_RE = re.compile(r"^\(\s*[a-z]\s*\)\s*", re.IGNORECASE)
_CLAIMED_AS_RE = re.compile(r"\(\s*claimed as\s+([^)]+)\)", re.IGNORECASE)
_PAREN_GROUP_RE = re.compile(r"\(([^)]*)\)?")
_PAREN_SIDE_RE = re.compile(r"^(?:right|left|bilateral)$", re.IGNORECASE)
_PAREN_AND_RE = re.compile(r"^and\s+(.+)$", re.IGNORECASE)
_LEADING_ARTICLE_RE = re.compile(
    r"^(?:(?:a|an|the|any|his|her|their|current|currently diagnosed|claimed)\s+)+",
    re.IGNORECASE,
)
_MULTI_DOT_RE = re.compile(r"\.{2,}")
_TRAILING_SIDE_RE = re.compile(r"^(.+?)\s+(right|left|bilateral)$", re.IGNORECASE)
_TRAILING_COND_RE = re.compile(r"\s+conditions?$", re.IGNORECASE)
_LEADING_SIDE_RE = re.compile(r"^(?:right|left|bilateral)\b", re.IGNORECASE)
_TWO_LETTERS_RE = re.compile(r"[A-Za-z]{2}")

_APOS = "['\u2019]?"
_MO_CX = r"(?P<c>(?:(?!the veteran)[^.?;:]){2,90}?)"
_MO_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"diagnos[ie]s of\s+" + _MO_CX + r"\s*,?\s+(?:that|which)\s+(?:is|are|was|were)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bthe veteran"
        + _APOS
        + r"s\s+"
        + _MO_CX
        + r"\s*,?\s+(?:(?:is|are|was|were|has been)\s+)?"
        r"(?:at least as likely|more likely|less likely|aggravated|proximately)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bthe claimed\s+"
        + _MO_CX
        + r"\s*,?\s+(?:which|that|was|were|is|are|has|had|began)\b",
        re.IGNORECASE,
    ),
)
_MO_LIST_RE = re.compile(
    r"\bto include:?\s*(?P<l>[A-Za-z0-9]\)\s.{2,400}?)\s+"
    r"(?:(?:that|which)\s+)?(?:is|are|was|were)\s+(?:at least as likely|more likely|less likely)",
    re.IGNORECASE,
)
_MO_LIST_ITEM_SPLIT_RE = re.compile(r"(?:^|\s)[A-Za-z0-9]\)\s+")
_MO_RESTATEMENT_START_RE = re.compile(
    r"RESTATEMENT OF REQUESTED OPINION|OPINION FROM GENERAL REMARKS",
    re.IGNORECASE,
)
_MO_RESTATEMENT_END_RE = re.compile(
    r"Indicate type of exam|MEDICAL OPINION FOR (?:DIRECT|SECONDARY)|SECTION (?:III|2)\b",
    re.IGNORECASE,
)
_MO_TO_INCLUDE_PLACEHOLDER_RE = re.compile(
    r"^\s*(?:claimed\s+)?conditions?\s*,?\s*(?:to include)?\s*$",
    re.IGNORECASE,
)
_MO_CR = r"(?P<c>[^.?;:,]{2,90}?)"
_MO_RATIONALE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"the claimed condition of\s+" + _MO_CR + r"\s+(?:was|is|were)\b", re.IGNORECASE),
    re.compile(
        r"claimed a disability pattern related to\s+" + _MO_CR + r"\s*(?=[.;,]|$)",
        re.IGNORECASE,
    ),
    re.compile(r"disability pattern for\s+" + _MO_CR + r"\s+is\b", re.IGNORECASE),
)
_MO_NON_COND_START_RE = re.compile(
    r"^\s*(?:in[- ]service|condition|injury|event|illness|disability)\b",
    re.IGNORECASE,
)
_MO_NON_COND_WORD_RE = re.compile(r"\b(?:records|support|whether)\b", re.IGNORECASE)

_QUALIFIER_BRACKETS_RE = re.compile(
    r"\((?:INCLUDING|EXCLUDING|EXCEPT|NOT INCLUDING|OTHER THAN)[^)]*\)?"
)
_MO_WRAPPER_PHRASES: tuple[str, ...] = (
    "MEDICAL OPINION",
    "DBQ MEDICAL OPINION",
    "TYPE OF MEDICAL OPINION",
    "MEDICAL OPINION FOR DIRECT",
)
_OPINION_FIELDS_RE = re.compile(
    r"(?:requested opinion|type of (?:exam|opinion))[^:\r\n]*:\s*\S",
    re.IGNORECASE,
)
_NON_ALPHA_RE = re.compile(r"[^A-Za-z]+")
_IMAGING_LINE_RE = re.compile(
    r"\b(?:views?|exam|examination|x-?ray|xr|description|procedure|study|"
    r"comments?|radiograph\w*|indication)\b",
    re.IGNORECASE,
)
_BODY_PART_ALT_RE = re.compile(
    r"\b(?P<p>" + "|".join(BODY_PARTS) + r")\b",
    re.IGNORECASE,
)
_SIDE_RE = re.compile(r"\b(right|left|bilateral|rt|lt)\b", re.IGNORECASE)
_PLURAL_KEEP_PARTS: frozenset[str] = frozenset({"ribs", "sinuses", "pelvis", "humerus"})
_DBQ_MISSPELL_RE = re.compile(
    r"\bDISAB[A-Z]*\s+BENEFITS?\s+QUEST[A-Z]*",
    re.IGNORECASE,
)


def _has_any(haystack: str, phrases: Sequence[str]) -> bool:
    return any(phrase in haystack for phrase in phrases)


def _title_words(text: str) -> str:
    return " ".join(word.capitalize() for word in text.lower().split())


def get_first_lines(text: str, count: int) -> list[str]:
    """Return up to `count` non-empty, stripped lines from `text`."""
    lines: list[str] = []
    for raw in _LINE_SPLIT_RE.split(text):
        stripped = raw.strip()
        if stripped:
            lines.append(stripped)
            if len(lines) >= count:
                break
    return lines


def new_result(label: str | None, confident: bool, reason: str) -> LabelResult:
    """Construct a LabelResult."""
    return LabelResult(label=label, confident=confident, reason=reason)


def complete_label(label: str, reason: str, rules: NamingRules) -> LabelResult:
    """Validate `label` against `rules.approved` (case-insensitive) and wrap in LabelResult."""
    if label in rules.approved or any(
        approved.casefold() == label.casefold() for approved in rules.approved
    ):
        return new_result(label, True, reason)
    return new_result(
        label,
        False,
        f"{reason}, but '{label}' is not on the approved names list",
    )


def get_condition_case(c: str, rules: NamingRules) -> str:
    """Title-case a condition name while preserving acronyms and minor words.

    Splits tokens on `[A-Za-z][A-Za-z']*` (avoiding `str.title()` apostrophe bugs),
    respecting `rules.keep_caps` (case-insensitive) and `MO_MINOR_WORDS`.
    """
    has_lower = bool(_HAS_LOWER_RE.search(c))
    keep_caps = {w.upper() for w in rules.keep_caps}
    parts = _WORD_SPLIT_RE.split(c)
    out: list[str] = []
    first = True
    for w in parts:
        if not _STARTS_ALPHA_RE.match(w):
            out.append(w)
            continue
        if w.upper() in keep_caps:
            out.append(w.upper())
        elif has_lower and len(w) >= 2 and _ALL_UPPER_RE.match(w):
            out.append(w)
        elif not first and w.lower() in MO_MINOR_WORDS:
            out.append(w.lower())
        else:
            out.append(w[0].upper() + w[1:].lower())
        first = False
    return "".join(out)


def get_clean_one_condition(
    c: str,
    side: str | None,
    rules: NamingRules,
) -> str | None:
    """Clean a single condition phrase; returns `'BAD'`, `None`, or formatted condition."""
    c = _LEADING_ARTICLE_RE.sub("", squeeze_whitespace(c))
    cut = len(c)
    for w in rules.cut_words:
        mm = re.search(r"\s" + re.escape(w) + r"(?=\s|$|[^A-Za-z])", c, flags=re.IGNORECASE)
        if mm is not None and mm.start() < cut:
            cut = mm.start()
    c = squeeze_whitespace(_MULTI_DOT_RE.sub(" ", c[:cut]).replace(",", " ")).strip(" .;:-")
    if _MO_QUESTION_WORDS_RE.search(c):
        return "BAD"
    mt = _TRAILING_SIDE_RE.match(c)
    if mt is not None:
        c = mt.group(1)
        if not side:
            side = mt.group(2)
    g = _TRAILING_COND_RE.sub("", c)
    if g != c and g.strip():
        c = g.strip()
    if side and not _LEADING_SIDE_RE.match(c):
        c = f"{side} {c}"
    if len(c) < 2 or len(c) > 60 or not _TWO_LETTERS_RE.search(c):
        return None
    return get_condition_case(c, rules)


def get_clean_conditions(raw: str, rules: NamingRules) -> list[str] | str | None:
    """Clean one raw MO condition (potentially yielding multiple via `(and ...)`).

    Returns a list of cleaned condition strings, `'BAD'` when the text is clearly
    part of the opinion question, or `None` when it does not look like a condition.
    """
    c = squeeze_whitespace(raw.replace("&", " and "))
    c = _LEADING_LETTER_ITEM_RE.sub("", c)
    m = _CLAIMED_AS_RE.search(c)
    if m is not None:
        c = m.group(1)

    side: str | None = None
    extra: list[str] = []
    cands: list[str] = []
    for b in _PAREN_GROUP_RE.finditer(c):
        inner = b.group(1).strip()
        if _PAREN_SIDE_RE.match(inner):
            side = inner
        else:
            m_and = _PAREN_AND_RE.match(inner)
            if m_and is not None:
                extra.append(m_and.group(1))
            elif inner:
                cands.append(inner)

    main = squeeze_whitespace(_PAREN_GROUP_RE.sub(" ", c))
    if cands and _MO_GENERIC_RE.search(re.sub(r"[,.]", "", main).strip()):
        main = cands[0].split(",", 1)[0]

    out: list[str] = []
    for idx, one in enumerate([main, *extra]):
        r = get_clean_one_condition(one, side, rules)
        if r == "BAD":
            return "BAD"
        if r is None:
            if idx == 0:
                return None
            continue
        out.append(r)
    return out


def get_mo_conditions(text: str, rules: NamingRules) -> list[str] | None:
    """Extract ordered, deduplicated conditions from a Medical Opinion DBQ."""
    blocks: list[str] = []
    for st in _MO_RESTATEMENT_START_RE.finditer(text):
        rest = text[st.end() :]
        end = _MO_RESTATEMENT_END_RE.search(rest)
        if end is not None:
            rest = rest[: end.start()]
        lines = [
            ln for ln in _LINE_SPLIT_RE.split(rest) if not _MO_FOOTER_RE.search(ln.strip())
        ]
        blocks.append(squeeze_whitespace(" ".join(lines)))

    sec = " . ".join(blocks)
    found: list[tuple[int, str]] = []
    for pattern in _MO_PATTERNS:
        for mt in pattern.finditer(sec):
            found.append((mt.start(), mt.group("c")))

    for ml in _MO_LIST_RE.finditer(sec):
        items = _MO_LIST_ITEM_SPLIT_RE.split(ml.group("l"))
        k = 0
        for item in items:
            stripped = item.strip()
            if stripped:
                found.append((ml.start("l") + k, stripped))
                k += 1

    found = [
        (at, raw)
        for at, raw in found
        if not _MO_TO_INCLUDE_PLACEHOLDER_RE.match(raw)
    ]

    if not found:
        all_text = squeeze_whitespace(text)
        for pattern in _MO_RATIONALE_PATTERNS:
            for mt in pattern.finditer(all_text):
                found.append((mt.start(), mt.group("c")))

    if not found:
        return None

    out: list[str] = []
    seen: set[str] = set()
    for _, raw in sorted(found, key=lambda pair: pair[0]):
        if _MO_NON_COND_START_RE.search(raw) or _MO_NON_COND_WORD_RE.search(raw):
            continue
        cs = get_clean_conditions(raw, rules)
        if cs is None or cs == "BAD":
            return None
        for cond in cs:
            key = cond.casefold()
            if key not in seen:
                seen.add(key)
                out.append(cond)

    return out if out else None


def new_mo_result(rules: NamingRules, text: str) -> LabelResult:
    """Build a LabelResult for a Medical Opinion DBQ, naming by condition when configured."""
    if rules.name_mo_by_condition and text and "CONDITION" in rules.mo_label:
        conds = get_mo_conditions(text, rules)
        if conds:
            joined = "; ".join(conds)
            if len(joined) <= 120:
                return new_result(
                    rules.mo_label.replace("CONDITION", joined),
                    True,
                    f"Medical Opinion DBQ for: {joined}",
                )
    return new_result(rules.mo_label, True, "Medical Opinion DBQ (condition not found)")


def test_dbq_header_line(s: str) -> bool:
    """Return True if `s` looks like a real DBQ title header rather than prose."""
    u = s.upper()
    if DBQ_PHRASE not in u:
        return False
    if "HAS/HAVE BEEN COMPLETED" in u:
        return False
    if u.startswith("THE DISABILITY BENEFITS"):
        return False
    if _has_any(u, PROSE_MARKERS):
        return False
    return True


def test_standalone_dbq_header(lines: Sequence[str]) -> bool:
    """Return True if `lines` contain a standalone (single- or two-line) DBQ header."""
    for ln in lines:
        s = ln.upper().strip()
        if not test_dbq_header_line(s):
            continue
        if len(s) <= 80:
            return True
        if s.startswith(DBQ_PHRASE):
            return True
        if "DEPARTMENT OF VETERANS AFFAIRS" in s:
            return True

    for i in range(len(lines) - 1):
        pair = squeeze_whitespace((lines[i] + " " + lines[i + 1]).upper())
        if not test_dbq_header_line(pair):
            continue
        if "DEPARTMENT OF VETERANS AFFAIRS" in pair or len(pair) <= 100:
            return True
    return False


def test_cprs_line(ln: str) -> bool:
    """Return True if `ln` starts with a CPRS note metadata prefix."""
    u = ln.upper()
    return any(u.startswith(prefix) for prefix in CPRS_PREFIXES)


def get_clean_title(s: str) -> str:
    """Strip qualifier brackets and VA DBQ boilerplate from a candidate title line."""
    t = _QUALIFIER_BRACKETS_RE.sub(" ", s.upper())
    for bp in BOILERPLATE:
        t = t.replace(bp, " ")
    return squeeze_whitespace(t)


def find_dbq_body(hay: str, rules: NamingRules) -> str | None:
    """Look up the first matching DBQ title rule in `rules.dbq_titles`."""
    h = hay.upper()
    for words, body in rules.dbq_titles:
        if words.upper() in h:
            return body
    return None


def get_standard_dbq_label(text: str, rules: NamingRules) -> LabelResult:
    """Identify a standard (non-MO) DBQ from its top 15 lines."""
    cand = get_first_lines(text, 15)
    for raw in cand:
        if test_cprs_line(raw):
            continue
        title = get_clean_title(raw)
        if not title:
            continue
        body = find_dbq_body(title, rules)
        if not body:
            compact = title.replace(" ", "")
            if compact and compact != title:
                body = find_dbq_body(compact, rules)
        if body:
            return complete_label(f"DBQ {body}", f"DBQ title '{raw}'", rules)

    for i in range(len(cand) - 1):
        if test_cprs_line(cand[i]) or test_cprs_line(cand[i + 1]):
            continue
        combined = get_clean_title(cand[i] + " " + cand[i + 1])
        if not combined:
            continue
        body = find_dbq_body(combined, rules)
        if body:
            return complete_label(
                f"DBQ {body}",
                f"DBQ title '{cand[i]} {cand[i + 1]}'",
                rules,
            )

    preview = " | ".join(cand[:3])
    return new_result(
        None,
        False,
        f"DBQ found, but its title wasn't recognized ({preview})",
    )


def test_looks_like_mo(up: str) -> bool:
    """Return True if uppercased text matches a Medical Opinion wrapper format."""
    u = up.upper()
    if "RESTATEMENT OF REQUESTED OPINION" not in u:
        return False
    return _has_any(u, _MO_WRAPPER_PHRASES)


def test_has_opinion_fields(text: str) -> bool:
    """Return True if `text` contains populated requested-opinion or exam-type fields."""
    return bool(_OPINION_FIELDS_RE.search(text))


def get_body_parts(text: str) -> str | None:
    """Extract up to 3 sided body part names from imaging description lines."""
    out: list[str] = []
    matched_lines = 0
    for ln in _LINE_SPLIT_RE.split(text):
        if not _IMAGING_LINE_RE.search(ln):
            continue
        matched_lines += 1
        if matched_lines > 40:
            break
        for m in _BODY_PART_ALT_RE.finditer(ln):
            p = m.group("p").lower()
            if p == "feet":
                p = "foot"
            elif p.endswith("s") and p not in _PLURAL_KEEP_PARTS:
                p = p[:-1]

            win_start = max(0, m.start() - 25)
            match_len = m.end() - m.start()
            win_end = min(len(ln), win_start + match_len + 50)
            win = ln[win_start:win_end]

            sd = _SIDE_RE.search(win)
            side = ""
            if sd is not None:
                sv = sd.group(1).lower()
                if sv == "rt":
                    side = "right"
                elif sv == "lt":
                    side = "left"
                else:
                    side = sv

            name = _title_words(f"{side} {p}".strip())
            if name not in out:
                out.append(name)
            if len(out) >= 3:
                break
        if len(out) >= 3:
            break

    return "; ".join(out) if out else None


def get_simple_rule_result(
    doc: DocRule,
    text: str,
    title_blob: str,
    rules: NamingRules,
) -> LabelResult | None:
    """Evaluate a Part 4 non-DBQ DocRule using `match_doc_rule`."""
    matched, pattern_match = match_doc_rule(doc, text, title_blob)
    if not matched:
        return None

    body: str | None = None
    if pattern_match is not None and len(pattern_match.groups()) >= 1:
        raw_group = pattern_match.group(1) or ""
        rb = _NON_ALPHA_RE.sub(" ", raw_group).strip()
        if rb:
            body = _title_words(rb)

    label = doc.label
    if "{bodypart}" in label:
        bp = get_body_parts(text)
        if not bp:
            return None
        return new_result(
            label.replace("{bodypart}", bp),
            True,
            f"matched the [{doc.label}] rule",
        )
    if "{body}" in label:
        if not body:
            return None
        label = label.replace("{body}", body)

    return complete_label(label, f"matched the [{doc.label}] rule", rules)


def test_mo_title(lines: Sequence[str]) -> bool:
    """Return True if the DBQ heading window around the DBQ header mentions MEDICAL OPINION."""
    for i in range(len(lines)):
        u = lines[i].upper()
        hit = test_dbq_header_line(u)
        if not hit and i < len(lines) - 1:
            hit = test_dbq_header_line(squeeze_whitespace(u + " " + lines[i + 1].upper()))
        if hit:
            start = max(0, i - 2)
            end = min(len(lines), i + 2)
            return "MEDICAL OPINION" in " ".join(lines[start:end]).upper()
    return False


def get_exam_label(text: str, rules: NamingRules) -> LabelResult:
    """Classify extracted exam PDF text against `rules` and return a LabelResult."""
    if not text or not text.strip():
        return new_result(None, False, "No readable text")

    text = _DBQ_MISSPELL_RE.sub(DBQ_PHRASE, text)
    up = text.upper()
    first = get_first_lines(text, 15)
    is_dbq = test_standalone_dbq_header(first)

    # DBQ Notification cover on page 1 with the real DBQ behind it: look deeper
    if not is_dbq and "HAS/HAVE BEEN COMPLETED" in up:
        all_lines = _LINE_SPLIT_RE.split(text)
        limit = min(len(all_lines), 80)
        for li in range(limit):
            if not test_dbq_header_line(all_lines[li].strip().upper()):
                continue
            rest = "\n".join(all_lines[li:])
            if test_mo_title(get_first_lines(rest, 15)):
                cand = new_mo_result(rules, rest)
            else:
                cand = get_standard_dbq_label(rest, rules)
            if cand.confident and cand.label:
                cand.reason = "Real DBQ found behind a DBQ Notification cover: " + cand.reason
                return cand

    if is_dbq and test_mo_title(first):
        return new_mo_result(rules, text)
    if is_dbq:
        return get_standard_dbq_label(text, rules)
    if test_looks_like_mo(up) and test_has_opinion_fields(text):
        return new_mo_result(rules, text)

    title_blob = " ".join(get_first_lines(text, 8)).upper()
    for doc in rules.doc_rules:
        res = get_simple_rule_result(doc, text, title_blob, rules)
        if res is not None:
            return res

    return new_result(None, False, "No naming rule matched this document")

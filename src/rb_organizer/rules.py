"""Parsers for Sorting Rules.txt and Naming Rules.txt.

Ports Read-RuleLines, Import-SortingRules, and Import-NamingRules from
RB C-File Organizer.bat with exact behavioral parity and cross-platform
POSIX folder path normalization.
"""

from __future__ import annotations

import re
from pathlib import Path

from rb_organizer.models import (
    DocRule,
    FolderRule,
    LetterRule,
    NamingRules,
    RuleRef,
    SortingRules,
    TidyMapping,
    TidyRule,
)

_PART_RE = re.compile(r"^==+\s*(.*?)\s*=*$")
_KV_RE = re.compile(r"^(.+?)\s*=\s*(.+)$")
_LETTER_RE = re.compile(r"^(.+?)\s*=\s*(\d+)$")
_FOLDER_HEADER_RE = re.compile(r"^\[([^\]]+)\](.*)$")
_ALWAYS_CREATE_RE = re.compile(r"\balways create\b", re.IGNORECASE)
_ALWAYS_CREATE_STRIP_RE = re.compile(r"\s*\balways create\b\s*", re.IGNORECASE)
_FOR_TYPE_RE = re.compile(r"^for\s+(.+)$", re.IGNORECASE)
_PATTERN_RE = re.compile(r"^pattern:\s*(.+)$", re.IGNORECASE)
_RENAME_TO_RE = re.compile(r"^rename to:\s*(.+)$", re.IGNORECASE)
_DOC_HEADER_RE = re.compile(r"^\[(.+)\]$")
_TITLE_RE = re.compile(r"^title:\s*(.+)$", re.IGNORECASE)
_ANYWHERE_RE = re.compile(r"^anywhere:\s*(.+)$", re.IGNORECASE)
_BOOL_TRUE_RE = re.compile(r"^(?:y|yes|true|on)$", re.IGNORECASE)
_NON_ALNUM_UPPER_RE = re.compile(r"[^A-Z0-9]")
_MULTI_SLASH_RE = re.compile(r"/+")


class RuleParseError(ValueError):
    """Raised when a rules file contains a syntax, semantic, or regex error."""

    def __init__(
        self,
        message: str,
        *,
        filename: str | None = None,
        line: int | None = None,
    ) -> None:
        super().__init__(message)
        self.filename = filename
        self.line = line


def squeeze_whitespace(text: str) -> str:
    """Collapse runs of whitespace to single spaces and strip ends."""
    return re.sub(r"\s+", " ", text).strip()


def normalize_folder_path(raw: str) -> str:
    """Normalize a rule folder path to canonical POSIX '/' segments."""
    cleaned = raw.strip().replace("\\", "/")
    cleaned = _MULTI_SLASH_RE.sub("/", cleaned).strip("/")
    return cleaned


def has_any_loose(text: str, phrases: list[str]) -> bool:
    """Match any phrase against text, ignoring line breaks/extra spaces and
    (for phrases with 10+ alphanumeric chars) punctuation.

    Matches Test-HasAnyLoose in RB C-File Organizer.bat.
    """
    squeezed = squeeze_whitespace(text).upper()
    compact_text: str | None = None
    for phrase in phrases:
        needle = squeeze_whitespace(phrase).upper()
        if needle in squeezed:
            return True
        compact_phrase = _NON_ALNUM_UPPER_RE.sub("", needle)
        if len(compact_phrase) >= 10:
            if compact_text is None:
                compact_text = _NON_ALNUM_UPPER_RE.sub("", squeezed)
            if compact_phrase in compact_text:
                return True
    return False


def match_doc_rule(
    doc: DocRule,
    text: str,
    title_blob: str,
) -> tuple[bool, re.Match[str] | None]:
    """Evaluate a Part 4 DocRule using OR-within-type and AND-across-types.

    Returns (matched, pattern_match), where pattern_match is the first matching
    re.Match when doc.patterns is non-empty (or None otherwise).
    """
    if not (doc.title_phrases or doc.anywhere_phrases or doc.patterns):
        return (False, None)
    if doc.title_phrases and not has_any_loose(title_blob, doc.title_phrases):
        return (False, None)
    if doc.anywhere_phrases and not has_any_loose(text, doc.anywhere_phrases):
        return (False, None)

    pattern_match: re.Match[str] | None = None
    if doc.patterns:
        for pattern in doc.patterns:
            match = pattern.search(text)
            if match is not None:
                pattern_match = match
                break
        if pattern_match is None:
            return (False, None)

    return (True, pattern_match)


def read_rule_lines(path: str | Path) -> list[RuleRef]:
    """Read non-empty, non-comment lines from a rule file with 1-based line numbers.

    Opens with UTF-8-SIG so a leading UTF-8 BOM is stripped automatically.
    """
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Can't find the rules file:\n{file_path}")

    refs: list[RuleRef] = []
    with file_path.open("r", encoding="utf-8-sig") as handle:
        for line_num, raw in enumerate(handle, start=1):
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            refs.append(RuleRef(line=line_num, text=stripped))
    return refs


def get_part_name(line: str) -> str | None:
    """Extract the uppercase heading name from a '== PART ... ==' line, or None."""
    match = _PART_RE.match(line)
    if not match:
        return None
    name = match.group(1).strip().upper()
    return name or None


def _compile_pattern(pat: str, filename: str, line: int) -> re.Pattern[str]:
    try:
        return re.compile(pat, re.IGNORECASE)
    except re.error as exc:
        raise RuleParseError(
            f"{filename}, line {line}: the pattern '{pat}' isn't valid ({exc}).",
            filename=filename,
            line=line,
        ) from exc


def load_sorting_rules(path: str | Path) -> SortingRules:
    """Parse Sorting Rules.txt into a SortingRules model."""
    file_path = Path(path)
    filename = file_path.name
    rules = SortingRules()

    part = ""
    cur: FolderRule | None = None
    tidy_seen = False
    tidy_folder: str | None = None
    tidy_match: str | None = None
    tidy_rest: str | None = None

    for ref in read_rule_lines(file_path):
        text = ref.text
        part_name = get_part_name(text)
        if part_name is not None:
            if "FILE NAME" in part_name:
                part = "name"
            elif "LETTERS TO READ" in part_name or "FILES TO READ" in part_name:
                part = "letters"
            elif "MAY GO" in part_name:
                part = "allowed"
            elif "TIDY" in part_name:
                part = "tidy"
                tidy_seen = True
                tidy_folder = None
                tidy_match = None
                tidy_rest = None
            elif "TEXT" in part_name:
                part = "text"
            else:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: unknown part heading '{text}'.",
                    filename=filename,
                    line=ref.line,
                )
            cur = None
            continue

        if part == "tidy":
            kv_match = _KV_RE.match(text)
            if not kv_match:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: expected 'setting = folder', got '{text}'.",
                    filename=filename,
                    line=ref.line,
                )
            raw_key = kv_match.group(1).strip()
            key = raw_key.upper()
            val = normalize_folder_path(kv_match.group(2))
            if key.startswith("FOLDER"):
                tidy_folder = val
            elif key.startswith("MATCHING"):
                tidy_match = val
            elif key.startswith("EVERYTHING ELSE"):
                tidy_rest = val
            else:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: unknown setting '{raw_key}'.",
                    filename=filename,
                    line=ref.line,
                )
            continue

        if part in ("name", "text"):
            hdr_match = _FOLDER_HEADER_RE.match(text)
            if hdr_match:
                raw_folders = hdr_match.group(1).split("|")
                folders = [
                    norm
                    for seg in raw_folders
                    if (norm := normalize_folder_path(seg))
                ]
                after = hdr_match.group(2).strip()
                for_type: str | None = None
                always = False

                if _ALWAYS_CREATE_RE.search(after):
                    always = True
                    after = _ALWAYS_CREATE_STRIP_RE.sub(" ", after).strip()

                if after:
                    for_match = _FOR_TYPE_RE.match(after) if part == "text" else None
                    if for_match:
                        for_type = for_match.group(1).strip()
                    else:
                        raise RuleParseError(
                            f"{filename}, line {ref.line}: after [ ] only 'always create' "
                            "(or, in Part 4, 'for <file type>') is allowed.",
                            filename=filename,
                            line=ref.line,
                        )

                if not folders:
                    raise RuleParseError(
                        f"{filename}, line {ref.line}: the [ ] brackets need a folder name.",
                        filename=filename,
                        line=ref.line,
                    )

                cur = FolderRule(
                    primary=folders[0],
                    fallback=folders[1] if len(folders) > 1 else None,
                    always_create=always,
                    phrases=[],
                    patterns=[],
                    raw_header=text,
                    line=ref.line,
                    for_type=for_type,
                    rename_to=None,
                    folders=folders,
                )
                if part == "name":
                    rules.by_name.append(cur)
                else:
                    rules.by_text.append(cur)
                continue

            if cur is None:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: '{text}' needs a [Folder Name] line above it.",
                    filename=filename,
                    line=ref.line,
                )

            pat_match = _PATTERN_RE.match(text)
            if pat_match:
                pat_str = pat_match.group(1).strip()
                cur.patterns.append(_compile_pattern(pat_str, filename, ref.line))
                continue

            ren_match = _RENAME_TO_RE.match(text)
            if ren_match:
                if part != "text" or not cur.for_type:
                    raise RuleParseError(
                        f"{filename}, line {ref.line}: 'rename to:' only works in a Part 4 "
                        "step marked 'for <file type>'.",
                        filename=filename,
                        line=ref.line,
                    )
                cur.rename_to = ren_match.group(1).strip()
                continue

            if part == "text":
                cur.phrases.append(squeeze_whitespace(text).upper())
            else:
                cur.phrases.append(text)
            continue

        if part == "letters":
            lt_match = _LETTER_RE.match(text)
            if not lt_match:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: expected 'text in the file name = pages', "
                    f"got '{text}'.",
                    filename=filename,
                    line=ref.line,
                )
            rules.letters.append(
                LetterRule(
                    name=lt_match.group(1).strip(),
                    pages=int(lt_match.group(2)),
                    line=ref.line,
                )
            )
            continue

        if part == "allowed":
            norm = normalize_folder_path(text)
            if norm:
                folded = norm.casefold()
                rules.allowed.add(folded)
                rules.allowed_display[folded] = norm
            continue

        raise RuleParseError(
            f"{filename}, line {ref.line}: '{text}' comes before the first == PART == heading.",
            filename=filename,
            line=ref.line,
        )

    if tidy_seen:
        if not (tidy_folder and tidy_match and tidy_rest):
            raise RuleParseError(
                f"{filename}, Part 5 needs all three lines: Folder =, "
                "Matching files go to =, Everything else goes to =.",
                filename=filename,
            )
        match_phrases: list[str] = []
        match_patterns: list[re.Pattern[str]] = []
        target_folded = tidy_match.casefold()
        for rule in rules.by_name:
            if rule.primary.casefold() == target_folded:
                match_phrases.extend(rule.phrases)
                match_patterns.extend(rule.patterns)
        rules.tidy = TidyRule(
            source_folder=tidy_folder,
            mappings=[
                TidyMapping(
                    target=tidy_match,
                    phrases=match_phrases,
                    patterns=match_patterns,
                )
            ],
            fallback=tidy_rest,
        )

    letter_names = {lt.name.casefold() for lt in rules.letters}
    for rule in rules.by_text:
        if rule.for_type and rule.for_type.casefold() not in letter_names:
            raise RuleParseError(
                f"{filename}, line {rule.line}: this step is 'for {rule.for_type}', "
                f"but '{rule.for_type}' isn't listed in Part 2.",
                filename=filename,
                line=rule.line,
            )

    return rules


def load_naming_rules(path: str | Path) -> NamingRules:
    """Parse Naming Rules.txt into a NamingRules model."""
    file_path = Path(path)
    filename = file_path.name
    rules = NamingRules()

    part = ""
    cur: DocRule | None = None

    for ref in read_rule_lines(file_path):
        text = ref.text
        part_name = get_part_name(text)
        if part_name is not None:
            if "SETTINGS" in part_name:
                part = "settings"
            elif "APPROVED" in part_name:
                part = "approved"
            elif "TITLE" in part_name:
                part = "titles"
            elif "OTHER" in part_name:
                part = "docs"
            else:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: unknown part heading '{text}'.",
                    filename=filename,
                    line=ref.line,
                )
            cur = None
            continue

        if part == "settings":
            kv_match = _KV_RE.match(text)
            if not kv_match:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: expected 'setting = value', got '{text}'.",
                    filename=filename,
                    line=ref.line,
                )
            raw_key = kv_match.group(1).strip()
            key = raw_key.upper()
            val = kv_match.group(2).strip()

            if key.startswith("RENAME FILES"):
                rules.rename_contains = val
            elif key.startswith("MEDICAL OPINION"):
                rules.mo_label = val
            elif key.startswith("MOST PAGES"):
                try:
                    pages = int(val)
                except ValueError as exc:
                    raise RuleParseError(
                        f"{filename}, line {ref.line}: expected a number for '{raw_key}', "
                        f"got '{val}'.",
                        filename=filename,
                        line=ref.line,
                    ) from exc
                rules.max_pages = max(1, pages)
            elif key.startswith("NAME MEDICAL OPINIONS"):
                rules.name_mo_by_condition = bool(_BOOL_TRUE_RE.match(val))
            elif key.startswith("KEEP WORDS IN BRACKETS"):
                rules.keep_mo_brackets = bool(_BOOL_TRUE_RE.match(val))
            elif key.startswith("CUT CONDITION"):
                rules.cut_words = [w.strip() for w in val.split(",") if w.strip()]
            elif key.startswith("KEEP IN CAPITALS"):
                for word in val.split(","):
                    cleaned = word.strip()
                    if cleaned:
                        rules.keep_caps.add(cleaned.upper())
            else:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: unknown setting '{raw_key}'.",
                    filename=filename,
                    line=ref.line,
                )
            continue

        if part == "approved":
            rules.approved.add(text)
            continue

        if part == "titles":
            kv_match = _KV_RE.match(text)
            if not kv_match:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: expected 'TITLE WORDS = Name', got '{text}'.",
                    filename=filename,
                    line=ref.line,
                )
            needle = kv_match.group(1).strip().upper()
            body = kv_match.group(2).strip()
            rules.dbq_titles.append((needle, body))
            continue

        if part == "docs":
            doc_match = _DOC_HEADER_RE.match(text)
            if doc_match:
                label = doc_match.group(1).strip()
                if not label:
                    raise RuleParseError(
                        f"{filename}, line {ref.line}: the [ ] brackets need a document name.",
                        filename=filename,
                        line=ref.line,
                    )
                cur = DocRule(label=label, line=ref.line)
                rules.doc_rules.append(cur)
                continue

            if cur is None:
                raise RuleParseError(
                    f"{filename}, line {ref.line}: '{text}' needs a [New name] line above it.",
                    filename=filename,
                    line=ref.line,
                )

            title_match = _TITLE_RE.match(text)
            if title_match:
                cur.title_phrases.append(squeeze_whitespace(title_match.group(1)).upper())
                continue

            any_match = _ANYWHERE_RE.match(text)
            if any_match:
                cur.anywhere_phrases.append(squeeze_whitespace(any_match.group(1)).upper())
                continue

            pat_match = _PATTERN_RE.match(text)
            if pat_match:
                pat_str = pat_match.group(1).strip()
                cur.patterns.append(_compile_pattern(pat_str, filename, ref.line))
                continue

            raise RuleParseError(
                f"{filename}, line {ref.line}: lines here must start with title:, "
                f"anywhere: or pattern: (got '{text}').",
                filename=filename,
                line=ref.line,
            )

        raise RuleParseError(
            f"{filename}, line {ref.line}: '{text}' comes before the first == PART == heading.",
            filename=filename,
            line=ref.line,
        )

    rules.approved.add(rules.mo_label)
    return rules

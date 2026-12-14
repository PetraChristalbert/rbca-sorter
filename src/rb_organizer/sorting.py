"""Cross-platform C-File folder resolution, filename sanitization, and rule lookup."""

from __future__ import annotations

import errno
import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from rb_organizer.macos_fs import (
    clean_pasted_path,
    coordinate_folder_read,
    resolve_accessible_path,
)
from rb_organizer.models import FolderRule, SortingRules
from rb_organizer.rules import normalize_folder_path, squeeze_whitespace

_CFILE_MARKERS: tuple[str, ...] = (
    "Miscellaneous",
    "VA Treatment Records",
    "Service Records",
    "Decision Letters",
    "Original Claim",
    "VA Correspondence",
    "Appeals",
    "Service Treatment Records",
    "Private Medical Records",
    "Lay Statements",
    "Other Evidence",
)
_CFILE_MARKERS_CF: frozenset[str] = frozenset(
    unicodedata.normalize("NFC", m).casefold() for m in _CFILE_MARKERS
)


@dataclass
class ResolutionResult:
    """Detailed outcome of resolving a user-supplied C-File folder path."""

    cfile_path: Path | None
    note: str | None = None
    error: str | None = None
    err_no: int | None = None
    checked_path: str = ""
    subfolders_seen: list[str] | None = None
_INVALID_FILENAME_CHARS_RE = re.compile(r'[\\:*?"<>|\x00-\x08\x0b\x0c\x0e-\x1f]')
_AMP_PRESERVE_CP_RE = re.compile(r"(C&P\s+Exam)|&", re.IGNORECASE)
_WHITESPACE_RE = re.compile(r"\s+")
_NON_ALNUM_UPPER_RE = re.compile(r"[^A-Z0-9]")


def find_subfolder(parent: str | Path, name: str) -> Path | None:
    """Find a direct child directory of parent matching name case-insensitively."""
    target = name.strip()
    if not target:
        return None

    target_folded = target.casefold()
    parent_path = Path(parent)
    ci_matches: list[Path] = []

    try:
        with os.scandir(parent_path) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir():
                        continue
                except OSError:
                    continue
                if entry.name == target:
                    return Path(entry.path)
                if entry.name.casefold() == target_folded:
                    ci_matches.append(Path(entry.path))
    except OSError:
        return None

    if not ci_matches:
        return None
    ci_matches.sort(key=lambda p: p.name)
    return ci_matches[0]


def join_cfile_path(cfile: str | Path, rel: str) -> Path:
    """Split a POSIX relative path on '/' and join its segments onto cfile."""
    base = Path(cfile)
    normalized = normalize_folder_path(rel)
    if not normalized:
        return base
    return base.joinpath(*normalized.split("/"))


def find_cfile_folder(cfile: str | Path, name: str) -> Path | None:
    """Locate a folder inside a C-File case-insensitively.

    If name contains '/', resolve it as an exact relative path from cfile.
    Otherwise, check direct subfolders first, then 1 level down if unique.
    """
    cfile_path = Path(cfile)
    if not cfile_path.is_dir():
        return None

    rel = normalize_folder_path(name)
    if not rel:
        return None

    if "/" in rel:
        current = cfile_path
        for segment in rel.split("/"):
            found = find_subfolder(current, segment)
            if found is None:
                return None
            current = found
        return current

    direct = find_subfolder(cfile_path, rel)
    if direct is not None:
        return direct

    subdirs: list[Path] = []
    try:
        with os.scandir(cfile_path) as entries:
            for entry in entries:
                try:
                    if entry.is_dir():
                        subdirs.append(Path(entry.path))
                except OSError:
                    continue
    except OSError:
        return None

    matches: list[Path] = []
    for subdir in subdirs:
        hit = find_subfolder(subdir, rel)
        if hit is not None:
            matches.append(hit)
            if len(matches) > 1:
                return None

    return matches[0] if len(matches) == 1 else None


def test_is_cfile(path: str | Path) -> bool:
    """Return True if path is a directory containing a standard C-File marker folder (1 scandir)."""
    try:
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir():
                        continue
                except OSError:
                    continue
                if unicodedata.normalize("NFC", entry.name).casefold() in _CFILE_MARKERS_CF:
                    return True
    except OSError:
        return False
    return False


def abspath_path(path: str | Path) -> Path:
    """Normalize a path via os.path.abspath without dereferencing mount symlinks."""
    return Path(os.path.abspath(str(path)))


def _clean_input_path(path: str | Path) -> Path:
    return Path(clean_pasted_path(path))


def resolve_cfile_folder_detailed(path: str | Path) -> ResolutionResult:
    """Resolve a C-File root from path or a unique child (up to 2 levels), preserving OSError info."""
    cleaned = clean_pasted_path(path)
    if not cleaned:
        return ResolutionResult(
            cfile_path=None,
            error="No folder path was provided.",
            err_no=errno.ENOENT,
        )

    resolved, err_no = resolve_accessible_path(cleaned)
    if resolved is None:
        raw_p = Path(cleaned)
        if raw_p.is_file():
            return ResolutionResult(
                cfile_path=None,
                error=f"Dropped item is a file, not a folder: {raw_p.name}",
                err_no=errno.ENOTDIR,
                checked_path=cleaned,
            )
        if err_no == errno.EPERM or err_no == errno.EACCES:
            return ResolutionResult(
                cfile_path=None,
                error=(
                    f"macOS/OS denied permission to read '{cleaned}'. "
                    "Enable Full Disk Access for Terminal or use Browse Folder."
                ),
                err_no=err_no,
                checked_path=cleaned,
            )
        return ResolutionResult(
            cfile_path=None,
            error=(
                f"Folder not accessible: '{cleaned}' "
                "(if on Egnyte, ensure Egnyte is mounted/synced or try Browse Folder / Paste Path)."
            ),
            err_no=err_no,
            checked_path=cleaned,
        )

    coordinate_folder_read(resolved)

    if test_is_cfile(resolved):
        return ResolutionResult(cfile_path=resolved, note=None, checked_path=str(resolved))

    def _child_dirs(d: Path) -> tuple[list[Path], int | None]:
        out: list[Path] = []
        try:
            with os.scandir(d) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir() and not entry.name.startswith("."):
                            out.append(Path(entry.path))
                    except OSError:
                        continue
            return (out, None)
        except OSError as exc:
            return ([], exc.errno)

    level1, l1_err = _child_dirs(resolved)
    if l1_err is not None:
        return ResolutionResult(
            cfile_path=None,
            error=f"Cannot list folder '{resolved}': {os.strerror(l1_err)}",
            err_no=l1_err,
            checked_path=str(resolved),
        )

    matches1 = [c for c in level1 if test_is_cfile(c)]
    if len(matches1) == 1:
        found = matches1[0]
        return ResolutionResult(
            cfile_path=found,
            note=f"Using C-File subfolder '{found.name}' inside '{resolved.name}'.",
            checked_path=str(resolved),
        )
    if len(matches1) > 1:
        names = ", ".join(m.name for m in matches1[:4])
        return ResolutionResult(
            cfile_path=None,
            error=f"Multiple C-File folders found inside '{resolved.name}' ({names}). Pick one directly.",
            checked_path=str(resolved),
            subfolders_seen=[d.name for d in level1[:8]],
        )

    matches2: list[Path] = []
    for d1 in level1:
        d2_list, _ = _child_dirs(d1)
        for d2 in d2_list:
            if test_is_cfile(d2):
                matches2.append(d2)
                if len(matches2) > 1:
                    return ResolutionResult(
                        cfile_path=None,
                        error=f"Multiple C-File folders found inside '{resolved.name}'. Pick one directly.",
                        checked_path=str(resolved),
                        subfolders_seen=[d.name for d in level1[:8]],
                    )
    if len(matches2) == 1:
        rel = matches2[0].relative_to(resolved).as_posix()
        return ResolutionResult(
            cfile_path=matches2[0],
            note=f"Using C-File subfolder '{rel}' inside '{resolved.name}'.",
            checked_path=str(resolved),
        )

    subs = [d.name for d in level1[:8]]
    return ResolutionResult(
        cfile_path=None,
        error=(
            "That doesn't look like a C-File folder "
            f"(checked '{resolved.name}'; subfolders seen: {', '.join(subs) or 'none'})."
        ),
        checked_path=str(resolved),
        subfolders_seen=subs,
    )


def resolve_cfile_folder(path: str | Path) -> tuple[Path, str | None] | None:
    """Resolve a C-File root from path or a unique child directory (up to 2 levels down)."""
    res = resolve_cfile_folder_detailed(path)
    if res.cfile_path is None:
        return None
    return (res.cfile_path, res.note)


def sanitize_filename(name: str) -> str:
    """Enforce Windows-safe filename rules while preserving 'C&P Exam'."""
    cleaned = name.replace("/", "-")
    cleaned = _INVALID_FILENAME_CHARS_RE.sub("", cleaned)
    cleaned = _AMP_PRESERVE_CP_RE.sub(
        lambda m: m.group(1) if m.group(1) else " and ",
        cleaned,
    )
    cleaned = _WHITESPACE_RE.sub(" ", cleaned)
    return cleaned.lstrip().rstrip(" .")


def find_folder_by_name(
    name: str,
    sort_rules: SortingRules,
) -> tuple[FolderRule, str] | None:
    """Match a filename against Part 1 (by_name) sorting rules."""
    if not name or not name.strip():
        return None

    name_folded = name.casefold()
    for rule in sort_rules.by_name:
        for phrase in rule.phrases:
            if phrase and phrase.casefold() in name_folded:
                return (rule, phrase)
        for pattern in rule.patterns:
            if pattern.search(name) is not None:
                return (rule, f"pattern: {pattern.pattern}")
    return None


def find_folder_by_text(
    text: str,
    sort_rules: SortingRules,
    file_type: str | None = None,
) -> tuple[FolderRule, str] | None:
    """Match extracted document text against Part 4 (by_text) sorting rules."""
    if not text or not text.strip():
        return None

    file_type_folded = file_type.strip().casefold() if file_type and file_type.strip() else None
    squeezed_raw = squeeze_whitespace(text)
    squeezed_upper = squeezed_raw.upper()
    compact_text: str | None = None

    for rule in sort_rules.by_text:
        if rule.for_type is not None:
            if file_type_folded is None or rule.for_type.strip().casefold() != file_type_folded:
                continue

        for phrase in rule.phrases:
            needle = squeeze_whitespace(phrase).upper()
            if not needle:
                continue
            if needle in squeezed_upper:
                return (rule, phrase)
            compact_phrase = _NON_ALNUM_UPPER_RE.sub("", needle)
            if len(compact_phrase) >= 10:
                if compact_text is None:
                    compact_text = _NON_ALNUM_UPPER_RE.sub("", squeezed_upper)
                if compact_phrase in compact_text:
                    return (rule, phrase)

        for pattern in rule.patterns:
            if pattern.search(text) is not None or pattern.search(squeezed_raw) is not None:
                return (rule, f"pattern: {pattern.pattern}")

    return None

"""Copilot prompt builder, response parser, and document-evidence verifier."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from rb_organizer.models import NamingRules, ReviewItem, SortingRules, new_row_id
from rb_organizer.naming import get_exam_label
from rb_organizer.pdf_reader import alpha_count
from rb_organizer.platform_paths import get_copilot_prompt_path
from rb_organizer.read_cache import ReadCache
from rb_organizer.sorting import (
    abspath_path,
    find_cfile_folder,
    find_folder_by_text,
    find_subfolder,
    join_cfile_path,
    sanitize_filename,
)

CFILE_FOLDERS: tuple[str, ...] = (
    "Appeals",
    "Decision Letters",
    "Lay Statements",
    "Miscellaneous",
    "Original Claim",
    "Other Evidence",
    "Private Medical Records",
    "Service Records",
    "Service Treatment Records",
    "VA Correspondence",
    "VA Treatment Records",
)

STANDARD_FOLDERS: tuple[str, ...] = CFILE_FOLDERS + (
    "Original Claim/0995-526-ITF",
    "Original Claim/Other Claim Files",
)

_COPILOT_STOP_WORDS = frozenset(
    {"and", "the", "with", "other", "for", "dbq", "exam", "imaging", "conditions", "condition"}
)
_TARGET_RE = re.compile(r"^(\d{8})\s*-\s*(.+?)\s*-\s*(\d+)(.*)\.pdf$", re.IGNORECASE)
_WINDOWS_ILLEGAL_RE = re.compile(r'[\\/:*?"<>|]')


@dataclass
class CopilotTarget:
    folder: str
    path: str
    name: str
    kind: str  # "Exam", "VA Memo", "UNKNOWN"


@dataclass
class CopilotRow:
    folder: str | None
    name: str
    new_name: str
    move_to: str | None
    is_new: bool
    kind: str  # "Rename", "NoChange", "Attention"
    reason: str


@dataclass
class CopilotParsed:
    rows: list[CopilotRow] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class CopilotCheckResult:
    items: list[ReviewItem] = field(default_factory=list)
    attention: list[ReviewItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def get_copilot_targets(cfile: str | Path, name_rules: NamingRules) -> list[CopilotTarget]:
    """Find remaining unnamed C&P exams, MO DBQ placeholders, VA Memo, and UNKNOWN PDFs."""
    out: list[CopilotTarget] = []
    for folder_name in ("VA Treatment Records", "Miscellaneous"):
        sub = find_subfolder(cfile, folder_name)
        if sub is None:
            continue
        for f in sorted(
            (p for p in sub.iterdir() if p.is_file() and p.name.lower().endswith(".pdf")),
            key=lambda p: p.name.casefold(),
        ):
            m = _TARGET_RE.match(f.name)
            if not m:
                continue
            mid = re.sub(r"\s+", " ", m.group(2)).strip()
            kind: str | None = None
            if (
                mid.casefold() == "c&p exam"
                or mid.casefold() == f"c&p exam - {name_rules.mo_label}".casefold()
            ):
                kind = "Exam"
            elif re.match(r"^(?:VA Memo|UNKNOWN)$", mid, re.IGNORECASE):
                kind = mid
            if kind:
                out.append(
                    CopilotTarget(
                        folder=folder_name,
                        path=str(f),
                        name=f.name,
                        kind=kind,
                    )
                )
    return out


def build_copilot_prompt(
    targets: list[CopilotTarget],
    prompt_path: str | Path | None = None,
) -> str:
    """Combine Copilot Prompt.txt with Section 11 target file list."""
    p_path = Path(prompt_path) if prompt_path else get_copilot_prompt_path()
    if not p_path.is_file():
        raise FileNotFoundError(f"Can't find the prompt file:\n{p_path}")

    base = p_path.read_text(encoding="utf-8-sig").rstrip()
    lines = [
        base,
        "",
        "",
        "11. FILES TO DO NOW",
        "-------------------",
        "",
        (
            "The files the app could already read have been renamed. Only these files "
            "are left. Return exactly one line for each of them, and no others:"
        ),
        "",
    ]
    for t in targets:
        lines.append(f"    {t.folder} / {t.name}")
    return "\n".join(lines) + "\n"


def parse_copilot_answer(answer: str) -> CopilotParsed:
    """Parse Copilot's output lines and optional NOTES section."""
    rows: list[CopilotRow] = []
    notes: list[str] = []
    in_notes = False

    folders_pat = "|".join(re.escape(f) for f in CFILE_FOLDERS)
    normalized = re.sub(
        rf"\s+(?=(?:{folders_pat})\s*/\s*\d{{8}})",
        "\n",
        answer,
        flags=re.IGNORECASE,
    )
    normalized = re.sub(r"\s+(?=\**NOTES:)", "\n", normalized)

    for raw in normalized.splitlines():
        t = raw.strip().strip("`").strip()
        if not t:
            continue
        if re.match(r"^\**NOTES:?\**", t):
            in_notes = True
            rest = re.sub(r"^\**NOTES:?\**\s*", "", t)
            if rest:
                notes.append(rest)
            continue
        if in_notes:
            notes.append(t)
            continue

        t = re.sub(r"^(?:[-*\u2022]|\d+[.)])\s+", "", t).replace("**", "")
        t = re.sub(r"\s*(?:->|=>|\u2192)\s*", " -> ", t)
        if " -> " not in t:
            continue

        left, right = t.split(" -> ", 1)
        left = left.strip()
        right = right.strip()

        folder: str | None = None
        name = left
        if " / " in left:
            folder_part, name_part = left.split(" / ", 1)
            folder = folder_part.strip()
            name = name_part.strip()

        move_to: str | None = None
        mm = re.search(r"\|\s*MOVE TO:\s*(.+)$", right, re.IGNORECASE)
        if mm:
            move_to = mm.group(1).strip().rstrip(".")
            right = right[: mm.start()].strip()

        is_new = "[NEW NAME]" in right
        right = re.sub(r"\s*\[NEW NAME\]", "", right).strip()

        kind = "Rename"
        reason = ""
        m_nc = re.match(r"^NO CHANGE\s*\(?(.*?)\)?$", right)
        m_att = re.match(r"^ATTENTION:?\s*(.*)$", right)
        if m_nc:
            kind = "NoChange"
            reason = m_nc.group(1).strip()
        elif m_att:
            kind = "Attention"
            reason = m_att.group(1).strip()

        rows.append(
            CopilotRow(
                folder=folder,
                name=name,
                new_name=right,
                move_to=move_to,
                is_new=is_new,
                kind=kind,
                reason=reason,
            )
        )

    return CopilotParsed(rows=rows, notes=notes)


def _get_name_words(label: str) -> list[str]:
    cleaned = re.sub(r"[()\-;,]", " ", label)
    words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", cleaned)]
    seen: set[str] = set()
    out: list[str] = []
    for w in words:
        if w not in _COPILOT_STOP_WORDS and w not in seen:
            seen.add(w)
            out.append(w)
    return out


def _get_copilot_text(path: str, pages: int, read_cache: ReadCache) -> str | None:
    cached = read_cache.get_cached_only(path)
    if cached is not None and not cached.weak and cached.pages:
        return cached.text(pages)
    try:
        entry = read_cache.get_pages(path, pages, fast_only=True)
        if not entry.weak and entry.pages:
            return entry.text(pages)
    except Exception:
        pass
    return None


def verify_copilot_answer(
    cfile: str | Path,
    parsed: CopilotParsed,
    targets: list[CopilotTarget],
    sort_rules: SortingRules,
    name_rules: NamingRules,
    read_cache: ReadCache,
) -> CopilotCheckResult:
    """Verify Copilot's proposed renames/moves against C-File structure and document text."""
    cfile_str = str(abspath_path(cfile))
    result = CopilotCheckResult(notes=list(parsed.notes))
    by_name = {t.name.casefold(): t for t in targets}
    seen: set[str] = set()
    taken: set[str] = set()

    for r in parsed.rows:
        t = by_name.get(r.name.casefold())
        if t is None:
            result.attention.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path="",
                    name=r.name,
                    src_folder=r.folder or "",
                    action="SKIP",
                    new_name="NA",
                    target_folder="NA",
                    check_status="Check by hand",
                    needs_attention=True,
                    why="Copilot listed it, but it isn't a file left to rename (or the name doesn't match exactly)",
                )
            )
            continue

        if t.name.casefold() in seen:
            result.attention.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path=t.path,
                    name=t.name,
                    src_folder=t.folder,
                    action="SKIP",
                    new_name="NA",
                    target_folder="NA",
                    check_status="Check by hand",
                    needs_attention=True,
                    why="Copilot listed this file more than once",
                )
            )
            continue
        seen.add(t.name.casefold())

        if r.kind == "Attention":
            result.attention.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path=t.path,
                    name=t.name,
                    src_folder=t.folder,
                    action="SKIP",
                    new_name="NA",
                    target_folder="NA",
                    check_status="Check by hand",
                    needs_attention=True,
                    why=f"Copilot: {r.reason}",
                )
            )
            continue

        if r.kind == "NoChange" and not r.move_to:
            result.attention.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path=t.path,
                    name=t.name,
                    src_folder=t.folder,
                    action="SKIP",
                    new_name="NA",
                    target_folder="NA",
                    check_status="Check by hand",
                    needs_attention=True,
                    why=f"Copilot: no change ({r.reason})",
                )
            )
            continue

        new_name = t.name if r.kind == "NoChange" else r.new_name
        target_folder = t.folder
        why_list: list[str] = []

        if r.move_to:
            known = next(
                (f for f in CFILE_FOLDERS if f.casefold() == r.move_to.casefold()),
                None,
            )
            if known is None:
                why_list.append(f"'{r.move_to}' isn't a C-File folder")
            elif t.kind == "Exam":
                why_list.append("C&P exams stay where they are")
            else:
                target_folder = known

        m = _TARGET_RE.match(t.name)
        label = ""
        if new_name != t.name and m is not None:
            date_p, id_p, suffix_p = m.group(1), m.group(3), m.group(4)
            tail = f" - {id_p}{suffix_p}.pdf"
            if not new_name.lower().startswith(f"{date_p.lower()} - ") or not new_name.lower().endswith(
                tail.lower()
            ):
                why_list.append("the date or ID changed")
            elif _WINDOWS_ILLEGAL_RE.search(new_name):
                why_list.append("the name has characters Windows doesn't allow")
            else:
                label = new_name[11 : len(new_name) - len(tail)].strip()
                if t.kind == "Exam":
                    em = re.match(r"^C&P Exam - (.+)$", label)
                    if not em:
                        why_list.append('an exam\'s name must start with "C&P Exam - "')
                    else:
                        label = em.group(1)

        to_path = find_cfile_folder(cfile_str, target_folder) or join_cfile_path(
            cfile_str, target_folder
        )
        dest_file = to_path / new_name
        dest_key = str(dest_file).casefold()
        if abspath_path(dest_file) != abspath_path(t.path) and (
            dest_file.exists() or dest_key in taken
        ):
            why_list.append("a file with that name is already there")
        taken.add(dest_key)

        status = ""
        why_str = ""
        tick = False

        if not why_list:
            pages = name_rules.max_pages
            if t.kind != "Exam":
                lt = next(
                    (x for x in sort_rules.letters if x.name.casefold() == t.kind.casefold()),
                    None,
                )
                if lt is not None:
                    pages = lt.pages
            text = _get_copilot_text(t.path, pages, read_cache)
            if text is None or not text.strip():
                status = "Couldn't check (scan)"
                why_str = "Copilot read the page image; the app can't check scans quickly"
                tick = True
            else:
                app_label: str | None = None
                app_why = ""
                if t.kind == "Exam":
                    cls = get_exam_label(text, name_rules)
                    if cls.confident and cls.label and cls.label != name_rules.mo_label:
                        app_label = sanitize_filename(cls.label)
                else:
                    dest_hit = find_folder_by_text(text, sort_rules, t.kind)
                    dest_rule = dest_hit[0] if dest_hit is not None else None
                    if dest_rule is not None:
                        app_label = dest_rule.rename_to or t.kind
                        if dest_rule.primary.casefold() != target_folder.casefold():
                            app_why = f"the app's rules put it in {dest_rule.primary}"

                mine = label or t.kind
                if app_label and app_label.casefold() == mine.casefold() and not app_why:
                    status = "Verified"
                    why_str = "matches the app's own rules"
                    tick = True
                elif app_why:
                    why_list.append(app_why)
                elif app_label:
                    why_list.append(f"the app's rules say '{app_label}'")
                else:
                    flat = re.sub(r"[^a-z0-9]", "", text.lower())
                    missing = [w for w in _get_name_words(mine) if w not in flat]
                    if not missing:
                        status = "Verified"
                        why_str = "its words are in the document"
                        tick = True
                    elif alpha_count(text) < 400:
                        status = "Couldn't check (scan)"
                        why_str = (
                            "the PDF has almost no readable text; Copilot read the page image"
                        )
                        tick = True
                    else:
                        quoted = "', '".join(missing)
                        why_list.append(f"'{quoted}' isn't in the document")

        if why_list:
            status = "Check by hand"
            why_str = "; ".join(why_list)
            tick = False
        elif r.is_new:
            status = "New name - review"
            why_str = f"not on the approved list ({why_str})"
            tick = False

        is_move = target_folder.casefold() != t.folder.casefold()
        is_rename = new_name != t.name
        if not tick:
            action = "SKIP"
        elif is_move and is_rename:
            action = "RENAME_AND_SORT"
        elif is_move:
            action = "SORT"
        elif is_rename:
            action = "RENAME"
        else:
            action = "SKIP"

        result.items.append(
            ReviewItem(
                row_id=new_row_id(),
                file_path=t.path,
                name=t.name,
                src_folder=t.folder,
                action=action,
                new_name=new_name if is_rename else "NA",
                target_folder=target_folder if is_move else "NA",
                check_status=status,
                needs_attention=not tick,
                why=why_str,
            )
        )

    for t in targets:
        if t.name.casefold() not in seen:
            result.attention.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path=t.path,
                    name=t.name,
                    src_folder=t.folder,
                    action="SKIP",
                    new_name="NA",
                    target_folder="NA",
                    check_status="Check by hand",
                    needs_attention=True,
                    why="Copilot didn't list this file",
                )
            )

    return result

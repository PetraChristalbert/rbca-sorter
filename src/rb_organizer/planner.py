"""Parallel First Pass and Native Second Pass planner for RB C-File Organizer."""

from __future__ import annotations

import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from rb_organizer.models import (
    FolderRule,
    NamingRules,
    PlannedMove,
    ReviewItem,
    SortPlan,
    SortingRules,
    new_row_id,
)
from rb_organizer.naming import get_exam_label
from rb_organizer.read_cache import ReadCache
from rb_organizer.sorting import (
    abspath_path,
    find_cfile_folder,
    find_folder_by_name,
    find_folder_by_text,
    find_subfolder,
    join_cfile_path,
    sanitize_filename,
)

SCAN_WHY = "Scans (image PDFs) need Second Pass (Copilot or native OS OCR)."
_EXAM_FILENAME_RE = re.compile(r"^(\d{8})\s*-\s*(.+?)\s*-\s*(\d+)\.pdf$", re.IGNORECASE)

ProgressCallback = Callable[[int, int, str], None]


@dataclass
class _MoveCandidate:
    row_id: str
    name: str
    final_name: str
    src_folder: str
    from_path: str
    via: str
    folder: str
    folder_path: str
    to_path: str
    new_folder: bool
    always_create: bool
    alt_folder: str | None = None
    alt_path: str | None = None
    alt_to: str | None = None
    alt_is_source: bool = False
    fallback_for: str | None = None


@dataclass
class _RenameCandidate:
    name: str
    current_path: str
    folder: str
    move: _MoveCandidate | None = None


@dataclass
class _PlannedRename:
    row_id: str
    name: str
    new_name: str
    from_path: str
    folder: str
    move: _MoveCandidate | None
    why: str


@dataclass
class InternalPlan:
    """Rich plan preserving move/rename/fallback details before effective resolution."""

    cfile: str
    cfile_note: str | None = None
    moves: list[_MoveCandidate] = field(default_factory=list)
    renames: list[_PlannedRename] = field(default_factory=list)
    skips: list[ReviewItem] = field(default_factory=list)
    stays: list[ReviewItem] = field(default_factory=list)
    kept_count: int = 0
    notes: list[str] = field(default_factory=list)
    for_second_pass: list[ReviewItem] = field(default_factory=list)


@dataclass
class EffectivePlan:
    """Resolved execution plan after applying create_folders policy."""

    cfile: str
    cfile_note: str | None = None
    moves: list[PlannedMove] = field(default_factory=list)
    skips: list[ReviewItem] = field(default_factory=list)
    stays: list[ReviewItem] = field(default_factory=list)
    kept_count: int = 0
    notes: list[str] = field(default_factory=list)
    for_second_pass: list[ReviewItem] = field(default_factory=list)

    @property
    def unchanged_count(self) -> int:
        return self.kept_count


def _norm_key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _same_path(a: str | Path, b: str | Path) -> bool:
    return _norm_key(a) == _norm_key(b)


def _rel_folder(cfile: str, folder: str) -> str:
    try:
        rel = abspath_path(folder).relative_to(abspath_path(cfile))
        s = rel.as_posix()
        return "" if s == "." else s
    except ValueError:
        return Path(folder).name


def _check_cancel(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise InterruptedError("Scan cancelled by user.")


def _add_planned_move(
    plan: InternalPlan,
    src_folder: str,
    name: str,
    rule: FolderRule,
    via: str,
    claimed: set[str],
    new_name: str | None = None,
    quiet: bool = False,
) -> _MoveCandidate | None:
    final = new_name if new_name else name
    first = rule.folders[0]
    hit: tuple[str, Path] | None = None
    for f in rule.folders:
        p = find_cfile_folder(plan.cfile, f)
        if p is not None:
            hit = (f, p)
            break

    from_path = str(Path(src_folder) / name)
    src_rel = _rel_folder(plan.cfile, src_folder)

    if hit is not None and hit[0].casefold() == first.casefold():
        hit_path = hit[1]
        if _same_path(hit_path, src_folder) and final == name:
            if not quiet:
                plan.kept_count += 1
            return None
        to_path = str(hit_path / final)
        to_p = Path(to_path)
        from_p = Path(from_path)
        is_case_only_same = False
        if to_p.exists() and from_p.exists():
            try:
                is_case_only_same = os.path.samefile(from_p, to_p) and final != name
            except OSError:
                is_case_only_same = False
        if (to_p.exists() and not is_case_only_same) or _norm_key(to_path) in claimed:
            plan.skips.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path=from_path,
                    name=name,
                    src_folder=src_rel,
                    action="SKIP",
                    new_name="NA",
                    target_folder=first,
                    check_status="",
                    needs_attention=True,
                    why="A file with the same name is already there",
                )
            )
            return None
        mc = _MoveCandidate(
            row_id=new_row_id(),
            name=name,
            final_name=final,
            src_folder=src_folder,
            from_path=from_path,
            via=via,
            folder=first,
            folder_path=str(hit_path),
            to_path=to_path,
            new_folder=False,
            always_create=bool(rule.always_create),
        )
    else:
        folder_path = join_cfile_path(plan.cfile, first)
        to_path = str(folder_path / final)
        if _norm_key(to_path) in claimed:
            plan.skips.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path=from_path,
                    name=name,
                    src_folder=src_rel,
                    action="SKIP",
                    new_name="NA",
                    target_folder=first,
                    check_status="",
                    needs_attention=True,
                    why="Another file in this batch is going there with the same name",
                )
            )
            return None

        alt_folder: str | None = None
        alt_path: str | None = None
        alt_to: str | None = None
        alt_is_source = False
        if hit is not None:
            alt_folder = hit[0]
            alt_path = str(hit[1])
            alt_candidate = str(hit[1] / final)
            if _same_path(hit[1], src_folder) and final == name:
                alt_is_source = True
            elif not Path(alt_candidate).exists() and _norm_key(alt_candidate) not in claimed:
                alt_to = alt_candidate

        mc = _MoveCandidate(
            row_id=new_row_id(),
            name=name,
            final_name=final,
            src_folder=src_folder,
            from_path=from_path,
            via=via,
            folder=first,
            folder_path=str(folder_path),
            to_path=to_path,
            new_folder=True,
            always_create=bool(rule.always_create),
            alt_folder=alt_folder,
            alt_path=alt_path,
            alt_to=alt_to,
            alt_is_source=alt_is_source,
        )

    claimed.add(_norm_key(mc.to_path))
    if mc.alt_to:
        claimed.add(_norm_key(mc.alt_to))
    plan.moves.append(mc)
    return mc


def get_rename_decision(
    cand: _RenameCandidate,
    rules: NamingRules,
    claimed_names: set[str],
    read_cache: ReadCache,
    *,
    fast_only: bool = True,
) -> tuple[bool, str | None, str, bool, bool]:
    """Decide whether a C&P exam PDF should be renamed.

    Returns ``(ok, new_name, why, quiet, needs_second_pass)``.
    """
    m = _EXAM_FILENAME_RE.match(cand.name)
    if not m:
        return (False, None, "Name isn't in the 'YYYYMMDD - Type - ID.pdf' format", False, False)

    date_part, mid_raw, id_part = m.group(1), m.group(2), m.group(3)
    mid = re.sub(r"\s+", " ", mid_raw).strip()
    if not (
        mid.casefold() == "c&p exam"
        or mid.casefold() == f"c&p exam - {rules.mo_label}".casefold()
    ):
        return (False, None, "Already named", True, False)

    try:
        text_1 = read_cache.get_text(cand.current_path, 1, fast_only=fast_only)
        cls = get_exam_label(text_1, rules)
        if not (
            cls.confident
            and cls.label
            and cls.label != "DBQ Notification"
            and cls.label != rules.mo_label
        ):
            text_n = read_cache.get_text(cand.current_path, rules.max_pages, fast_only=fast_only)
            cls = get_exam_label(text_n, rules)
    except Exception as exc:
        return (False, None, f"Couldn't read the PDF ({exc})", False, False)

    if not (cls.confident and cls.label):
        if fast_only and read_cache.is_weak(cand.current_path):
            return (False, None, SCAN_WHY, False, True)
        return (False, None, "Not named. No match with naming rules.", False, False)

    safe = sanitize_filename(cls.label)
    new_name = f"{date_part} - C&P Exam - {safe} - {id_part}.pdf"
    if new_name == cand.name:
        return (False, None, "Already named correctly", True, False)

    new_key = _norm_key(Path(cand.folder) / new_name)
    if new_key in claimed_names:
        return (False, None, f"A file named '{new_name}' already exists", False, False)

    claimed_names.add(new_key)
    return (True, new_name, cls.reason, False, False)


def _parallel_prefetch(
    paths: list[str],
    pages_map: dict[str, int],
    read_cache: ReadCache,
    *,
    fast_only: bool,
    progress_cb: ProgressCallback | None,
    cancel_event: threading.Event | None,
    label_prefix: str,
) -> None:
    """Prefetch PDF pages in parallel using ThreadPoolExecutor (fitz is lock-protected)."""
    unique_paths = list(dict.fromkeys(paths))
    total = len(unique_paths)
    if total == 0:
        return
    workers = min(4, max(1, os.cpu_count() or 2), total)
    done_count = 0

    def _read_one(p: str) -> str:
        _check_cancel(cancel_event)
        read_cache.get_pages(p, pages_map.get(p, 1), fast_only=fast_only)
        return p

    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {pool.submit(_read_one, p): p for p in unique_paths}
        for fut in as_completed(futures):
            _check_cancel(cancel_event)
            p = futures[fut]
            done_count += 1
            try:
                fut.result()
            except InterruptedError:
                raise
            except Exception:
                pass
            if progress_cb is not None:
                progress_cb(done_count, total, f"{label_prefix}: {Path(p).name}")
    except InterruptedError:
        pool.shutdown(wait=False, cancel_futures=True)
        raise
    else:
        pool.shutdown(wait=True)


def get_sort_plan(
    cfile: str | Path,
    do_sort: bool,
    do_rename: bool,
    sort_rules: SortingRules,
    name_rules: NamingRules,
    read_cache: ReadCache,
    *,
    fast_only: bool = True,
    all_folders: bool = False,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> InternalPlan:
    """Build the full dry-run sort and rename plan for one C-File."""
    cfile_str = str(abspath_path(cfile))
    plan = InternalPlan(cfile=cfile_str)
    misc = find_subfolder(cfile_str, "Miscellaneous")
    vatr = find_subfolder(cfile_str, "VA Treatment Records")
    claimed: set[str] = set()

    listed: list[str] = [cfile_str]
    if misc is not None:
        listed.append(str(misc))

    def _is_listed(folder: str) -> bool:
        return any(_same_path(x, folder) for x in listed)

    if do_sort:
        if all_folders:
            sources = [cfile_str] + sorted(
                str(p) for p in Path(cfile_str).rglob("*") if p.is_dir()
            )
        else:
            sources = list(listed)
            if misc is None:
                plan.notes.append(
                    "No Miscellaneous folder - only loose files in the C-File itself were sorted."
                )

        left: list[tuple[str, str, bool]] = []
        for src in sources:
            quiet = not _is_listed(src)
            try:
                files = sorted(
                    (p for p in Path(src).iterdir() if p.is_file()),
                    key=lambda p: p.name.casefold(),
                )
            except OSError:
                continue
            for f in files:
                hit = find_folder_by_name(f.name, sort_rules)
                rule = hit[0] if hit is not None else None
                if rule is not None:
                    _add_planned_move(plan, src, f.name, rule, "File name", claimed, quiet=quiet)
                else:
                    left.append((src, f.name, quiet))

        # Prefetch readable PDFs in parallel
        prefetch_paths: list[str] = []
        prefetch_pages: dict[str, int] = {}
        for src, fname, _ in left:
            if not fname.lower().endswith(".pdf"):
                continue
            for lt in sort_rules.letters:
                if lt.name.casefold() in fname.casefold():
                    full = str(Path(src) / fname)
                    prefetch_paths.append(full)
                    prefetch_pages[full] = max(1, lt.pages)
                    break

        _parallel_prefetch(
            prefetch_paths,
            prefetch_pages,
            read_cache,
            fast_only=fast_only,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            label_prefix="Reading letter",
        )

        for src, fname, quiet in left:
            _check_cancel(cancel_event)
            full_path = str(Path(src) / fname)
            src_rel = _rel_folder(cfile_str, src)
            letter = next(
                (lt for lt in sort_rules.letters if lt.name.casefold() in fname.casefold()),
                None,
            )

            def _add_stay(why: str, second_pass: bool = False) -> None:
                if not quiet:
                    item = ReviewItem(
                        row_id=new_row_id(),
                        file_path=full_path,
                        name=fname,
                        src_folder=src_rel,
                        action="SKIP",
                        new_name="NA",
                        target_folder="NA",
                        check_status="",
                        needs_attention=not second_pass,
                        why=why,
                    )
                    plan.stays.append(item)
                    if second_pass:
                        plan.for_second_pass.append(item)

            if letter is None:
                _add_stay("Not sorted. No sorting rule matches it.")
                continue
            if not fname.lower().endswith(".pdf"):
                _add_stay("Not a PDF, so it was not read")
                continue

            try:
                text = read_cache.get_text(full_path, letter.pages, fast_only=fast_only)
                dest_hit = find_folder_by_text(text, sort_rules, letter.name)
                dest = dest_hit[0] if dest_hit is not None else None
                if dest is None and not fast_only:
                    text2 = read_cache.get_text(
                        full_path, 1, fast_only=False, rotate_180=True
                    )
                    dest_hit2 = find_folder_by_text(text2, sort_rules, letter.name)
                    dest = dest_hit2[0] if dest_hit2 is not None else None
                    if not text.strip():
                        text = text2
            except Exception as exc:
                plan.skips.append(
                    ReviewItem(
                        row_id=new_row_id(),
                        file_path=full_path,
                        name=fname,
                        src_folder=src_rel,
                        action="SKIP",
                        new_name="NA",
                        target_folder="(read it)",
                        check_status="",
                        needs_attention=True,
                        why=f"Couldn't read the PDF ({exc})",
                    )
                )
                continue

            if dest is not None:
                new_name: str | None = None
                if dest.rename_to:
                    new_name = re.sub(
                        re.escape(letter.name),
                        lambda _m: dest.rename_to or "",
                        fname,
                        flags=re.IGNORECASE,
                    )
                _add_planned_move(
                    plan, src, fname, dest, "Letter text", claimed, new_name=new_name, quiet=quiet
                )
            elif fast_only and read_cache.is_weak(full_path):
                _add_stay(SCAN_WHY, second_pass=True)
            elif not text.strip():
                _add_stay("No readable text found")
            else:
                _add_stay("Not sorted. No sorting rule matches it.")

    # Part 5: tidy Original Claim
    if do_sort and sort_rules.tidy is not None:
        td = sort_rules.tidy
        tidy_path = find_cfile_folder(cfile_str, td.source_folder)
        if tidy_path is not None and td.match_folder and td.fallback:
            planned_from = {_norm_key(mv.from_path) for mv in plan.moves}
            try:
                tidy_files = sorted(
                    (p for p in tidy_path.iterdir() if p.is_file()),
                    key=lambda p: p.name.casefold(),
                )
            except OSError:
                tidy_files = []
            for f in tidy_files:
                if _norm_key(f) in planned_from:
                    continue
                target = td.fallback
                via = "Tidy (no matching rule)"
                hit = find_folder_by_name(f.name, sort_rules)
                rule = hit[0] if hit is not None else None
                if rule is not None and rule.primary.casefold() == td.match_folder.casefold():
                    target = td.match_folder
                    via = "File name"
                elif f.name.lower().endswith(".pdf"):
                    letter = next(
                        (lt for lt in sort_rules.letters if lt.name.casefold() in f.name.casefold()),
                        None,
                    )
                    has_own = bool(
                        letter
                        and any(
                            r.for_type and r.for_type.casefold() == letter.name.casefold()
                            for r in sort_rules.by_text
                        )
                    )
                    if letter is not None and not has_own:
                        try:
                            text = read_cache.get_text(
                                str(f), letter.pages, fast_only=fast_only
                            )
                            dest_hit = find_folder_by_text(text, sort_rules, letter.name)
                            dest = dest_hit[0] if dest_hit is not None else None
                            if dest is not None and dest.primary.casefold() == td.match_folder.casefold():
                                target = td.match_folder
                                via = "Letter text"
                        except Exception:
                            pass
                tidy_rule = FolderRule(primary=target, always_create=True, folders=[target])
                _add_planned_move(plan, str(tidy_path), f.name, tidy_rule, via, claimed)

    if do_rename:
        vatr_path = str(vatr) if vatr is not None else str(Path(cfile_str) / "VA Treatment Records")
        cands: list[_RenameCandidate] = []
        taken: set[str] = set()
        moving = {_norm_key(mv.from_path) for mv in plan.moves}

        if all_folders:
            files = sorted(
                (p for p in Path(cfile_str).rglob("*") if p.is_file()),
                key=lambda p: str(p).casefold(),
            )
        elif vatr is not None:
            files = sorted(
                (p for p in vatr.iterdir() if p.is_file()),
                key=lambda p: p.name.casefold(),
            )
        else:
            files = []

        for f in files:
            taken.add(_norm_key(f))
            if f.name.lower().endswith(".pdf") and _norm_key(f) not in moving:
                cands.append(_RenameCandidate(name=f.name, current_path=str(f), folder=str(f.parent)))

        for mv in plan.moves:
            if all_folders or _same_path(mv.folder_path, vatr_path):
                taken.add(_norm_key(mv.to_path))
                if mv.final_name.lower().endswith(".pdf"):
                    cands.append(
                        _RenameCandidate(
                            name=mv.final_name,
                            current_path=mv.from_path,
                            folder=mv.folder_path,
                            move=mv,
                        )
                    )

        if vatr is None and not all_folders and not cands:
            plan.notes.append("No VA Treatment Records folder - nothing to rename.")

        exams = [
            c
            for c in cands
            if name_rules.rename_contains.casefold() in c.name.casefold()
        ]
        exam_prefetch: list[str] = []
        exam_pages: dict[str, int] = {}
        for c in exams:
            m = _EXAM_FILENAME_RE.match(c.name)
            if not m:
                continue
            mid = re.sub(r"\s+", " ", m.group(2)).strip().casefold()
            if mid in ("c&p exam", f"c&p exam - {name_rules.mo_label}".casefold()):
                exam_prefetch.append(c.current_path)
                exam_pages[c.current_path] = name_rules.max_pages

        _parallel_prefetch(
            exam_prefetch,
            exam_pages,
            read_cache,
            fast_only=fast_only,
            progress_cb=progress_cb,
            cancel_event=cancel_event,
            label_prefix="Reading exam",
        )

        for c in exams:
            _check_cancel(cancel_event)
            ok, new_name, why, quiet, second_pass = get_rename_decision(
                c, name_rules, taken, read_cache, fast_only=fast_only
            )
            if ok and new_name:
                plan.renames.append(
                    _PlannedRename(
                        row_id=c.move.row_id if c.move else new_row_id(),
                        name=c.name,
                        new_name=new_name,
                        from_path=c.current_path,
                        folder=c.folder,
                        move=c.move,
                        why=why,
                    )
                )
            elif not quiet:
                item = ReviewItem(
                    row_id=new_row_id(),
                    file_path=c.current_path,
                    name=c.name,
                    src_folder=_rel_folder(cfile_str, str(Path(c.current_path).parent)),
                    action="SKIP",
                    new_name="NA",
                    target_folder="NA",
                    check_status="",
                    needs_attention=not second_pass,
                    why=why,
                )
                plan.skips.append(item)
                if second_pass:
                    plan.for_second_pass.append(item)
            else:
                plan.kept_count += 1

    return plan


def get_effective_plan(plan: InternalPlan, create_folders: bool) -> EffectivePlan:
    """Resolve fallback folders and combine moves + renames into PlannedMove rows."""
    eff = EffectivePlan(
        cfile=plan.cfile,
        skips=list(plan.skips),
        stays=list(plan.stays),
        kept_count=plan.kept_count,
        notes=list(plan.notes),
        for_second_pass=list(plan.for_second_pass),
    )

    resolved_moves: dict[str, _MoveCandidate] = {}
    for mv in plan.moves:
        if not mv.new_folder or create_folders or mv.always_create:
            resolved_moves[mv.row_id] = mv
            continue
        if mv.alt_to and mv.alt_path and mv.alt_folder:
            alt_mv = replace(
                mv,
                to_path=mv.alt_to,
                folder_path=mv.alt_path,
                folder=mv.alt_folder,
                new_folder=False,
                fallback_for=mv.folder,
            )
            resolved_moves[mv.row_id] = alt_mv
        elif mv.alt_is_source:
            continue
        elif mv.alt_folder:
            eff.skips.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path=mv.from_path,
                    name=mv.name,
                    src_folder=_rel_folder(plan.cfile, mv.src_folder),
                    action="SKIP",
                    new_name="NA",
                    target_folder=mv.folder,
                    check_status="",
                    needs_attention=True,
                    why=(
                        f"No '{mv.folder}' folder, and a file with the same name "
                        f"is already in '{mv.alt_folder}'"
                    ),
                )
            )
        else:
            eff.skips.append(
                ReviewItem(
                    row_id=new_row_id(),
                    file_path=mv.from_path,
                    name=mv.name,
                    src_folder=_rel_folder(plan.cfile, mv.src_folder),
                    action="SKIP",
                    new_name="NA",
                    target_folder=mv.folder,
                    check_status="",
                    needs_attention=True,
                    why=(
                        f"This C-File has no '{mv.folder}' folder "
                        "(tick 'Create missing folders' to make it)"
                    ),
                )
            )

    rename_by_move_id: dict[str, _PlannedRename] = {}
    standalone_renames: list[_PlannedRename] = []
    for r in plan.renames:
        if r.move is not None:
            if r.move.row_id not in resolved_moves:
                eff.skips.append(
                    ReviewItem(
                        row_id=new_row_id(),
                        file_path=r.from_path,
                        name=r.name,
                        src_folder=_rel_folder(plan.cfile, r.folder),
                        action="SKIP",
                        new_name="NA",
                        target_folder="NA",
                        check_status="",
                        needs_attention=True,
                        why=f"Waiting on its move into {r.move.folder}",
                    )
                )
                continue
            rename_by_move_id[r.move.row_id] = r
        else:
            standalone_renames.append(r)

    for mv in resolved_moves.values():
        linked_rename = rename_by_move_id.get(mv.row_id)
        final_name = linked_rename.new_name if linked_rename else mv.final_name
        if linked_rename and mv.fallback_for:
            alt_dst = Path(mv.folder_path) / final_name
            if alt_dst.exists():
                eff.skips.append(
                    ReviewItem(
                        row_id=new_row_id(),
                        file_path=mv.from_path,
                        name=mv.name,
                        src_folder=_rel_folder(plan.cfile, mv.src_folder),
                        action="SKIP",
                        new_name="NA",
                        target_folder=mv.folder,
                        check_status="",
                        needs_attention=True,
                        why=f"A file named '{final_name}' already exists in '{mv.folder}'",
                    )
                )
                continue
        is_rename = final_name != mv.name
        action = "RENAME_AND_SORT" if is_rename else "SORT"
        eff.moves.append(
            PlannedMove(
                row_id=mv.row_id,
                src_folder=_rel_folder(plan.cfile, mv.src_folder),
                name=mv.name,
                new_name=final_name,
                target_folder=mv.folder,
                fallback_folder=mv.fallback_for,
                always_create=mv.always_create,
                via=mv.via,
                action=action,
                is_move=True,
                is_rename=is_rename,
                file_path=mv.from_path,
            )
        )

    for r in standalone_renames:
        eff.moves.append(
            PlannedMove(
                row_id=r.row_id,
                src_folder=_rel_folder(plan.cfile, r.folder),
                name=r.name,
                new_name=r.new_name,
                target_folder="NA",
                fallback_folder=None,
                always_create=False,
                via=r.why,
                action="RENAME",
                is_move=False,
                is_rename=True,
                file_path=r.from_path,
            )
        )

    return eff


def run_native_second_pass(
    cfile: str | Path,
    targets: list[ReviewItem],
    sort_rules: SortingRules,
    name_rules: NamingRules,
    read_cache: ReadCache,
    *,
    progress_cb: ProgressCallback | None = None,
    cancel_event: threading.Event | None = None,
) -> list[ReviewItem]:
    """Process remaining weak/scanned files using full native OS OCR."""
    if not targets:
        return []

    cfile_str = str(abspath_path(cfile))
    paths = [t.file_path for t in targets]
    pages_map: dict[str, int] = {}
    for t in targets:
        if name_rules.rename_contains.casefold() in t.name.casefold():
            pages_map[t.file_path] = name_rules.max_pages
        else:
            lt = next(
                (x for x in sort_rules.letters if x.name.casefold() in t.name.casefold()),
                None,
            )
            pages_map[t.file_path] = lt.pages if lt else name_rules.max_pages

    _parallel_prefetch(
        paths,
        pages_map,
        read_cache,
        fast_only=False,
        progress_cb=progress_cb,
        cancel_event=cancel_event,
        label_prefix="OCR reading",
    )

    taken: set[str] = set()
    for p in Path(cfile_str).rglob("*"):
        if p.is_file():
            taken.add(_norm_key(p))

    results: list[ReviewItem] = []
    for item in targets:
        _check_cancel(cancel_event)
        p = Path(item.file_path)
        new_name = "NA"
        target_folder = "NA"
        action = "SKIP"
        why = item.why
        needs_attention = False

        if name_rules.rename_contains.casefold() in item.name.casefold():
            cand = _RenameCandidate(name=item.name, current_path=item.file_path, folder=str(p.parent))
            ok, decided_name, decided_why, quiet, _ = get_rename_decision(
                cand, name_rules, taken, read_cache, fast_only=False
            )
            if ok and decided_name:
                new_name = decided_name
                action = "RENAME"
                why = decided_why
            elif not quiet:
                needs_attention = True
                why = decided_why
        else:
            lt = next(
                (x for x in sort_rules.letters if x.name.casefold() in item.name.casefold()),
                None,
            )
            if lt is not None:
                text = read_cache.get_text(item.file_path, lt.pages, fast_only=False)
                dest_hit = find_folder_by_text(text, sort_rules, lt.name)
                dest = dest_hit[0] if dest_hit is not None else None
                if dest is None:
                    text2 = read_cache.get_text(
                        item.file_path, 1, fast_only=False, rotate_180=True
                    )
                    dest_hit2 = find_folder_by_text(text2, sort_rules, lt.name)
                    dest = dest_hit2[0] if dest_hit2 is not None else None
                if dest is not None:
                    target_folder = dest.primary
                    if dest.rename_to:
                        new_name = re.sub(
                            re.escape(lt.name),
                            lambda _m: dest.rename_to or "",
                            item.name,
                            flags=re.IGNORECASE,
                        )
                        action = "RENAME_AND_SORT"
                    else:
                        action = "SORT"
                    why = "Letter text (OCR)"
                else:
                    needs_attention = True
                    why = "Not sorted. No sorting rule matches it."

        results.append(
            ReviewItem(
                row_id=item.row_id,
                file_path=item.file_path,
                name=item.name,
                src_folder=item.src_folder,
                action=action,
                new_name=new_name,
                target_folder=target_folder,
                check_status="Verified (OS OCR)" if action != "SKIP" else "Needs manual check",
                needs_attention=needs_attention,
                why=why,
            )
        )

    return results

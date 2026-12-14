"""Plan execution, Test Run copying, Egnyte-safe file moves, and 7-day Undo."""

from __future__ import annotations

import csv
import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from rb_organizer.models import PlannedMove, ReviewItem
from rb_organizer.planner import EffectivePlan
from rb_organizer.platform_paths import (
    DESKTOP_TEST_RUNS_DIR_NAME,
    get_desktop_dir,
    get_logs_dir,
)
from rb_organizer.read_cache import ReadCache
from rb_organizer.sorting import abspath_path, join_cfile_path

_OS_JUNK_FILES = {".ds_store", "thumbs.db", "desktop.ini"}


@dataclass
class BatchEntry:
    action: str  # "NewFolder", "Move", "Rename"
    from_path: str
    to_path: str


@dataclass
class ExecResult:
    done: list[BatchEntry] = field(default_factory=list)
    fails: list[str] = field(default_factory=list)
    succeeded_row_ids: set[str] = field(default_factory=set)
    failed_row_ids: dict[str, str] = field(default_factory=dict)
    remapped_paths: dict[str, str] = field(default_factory=dict)


@dataclass
class UndoResult:
    undone: int = 0
    fails: list[str] = field(default_factory=list)


@dataclass
class LastBatch:
    file_path: Path
    cfile: str
    when: datetime
    rows: list[dict[str, str]]


def _move_with_retry(
    src: Path,
    dst: Path,
    delays: tuple[float, ...] = (0.5, 1.0, 2.0),
) -> None:
    """Move or rename a file with exponential retry-backoff for Egnyte/cloud-drive locks."""
    last_exc: Exception | None = None
    for idx in range(len(delays) + 1):
        try:
            shutil.move(str(src), str(dst))
            return
        except OSError as exc:
            last_exc = exc
            if idx < len(delays):
                time.sleep(delays[idx])
    if last_exc is not None:
        raise last_exc


def _create_missing_dirs(target_dir: Path, done: list[BatchEntry]) -> None:
    if target_dir.is_dir():
        return
    missing: list[Path] = []
    cur = target_dir
    while cur and not cur.exists():
        missing.append(cur)
        if cur.parent == cur:
            break
        cur = cur.parent
    for d in reversed(missing):
        d.mkdir(exist_ok=True)
        done.append(BatchEntry(action="NewFolder", from_path="", to_path=str(d)))


def _safe_move_or_rename(src: Path, dst: Path) -> None:
    """Move/rename *src* to *dst*, handling case-only renames on APFS/NTFS."""
    if dst.exists():
        try:
            same = os.path.samefile(src, dst)
        except OSError:
            same = False
        if not same:
            raise FileExistsError("a file with that name already exists")
        if src.name == dst.name and abspath_path(src.parent) == abspath_path(dst.parent):
            return
        tmp = src.with_name(f".__rb_tmp_{int(time.time() * 1000000)}_{src.name}")
        _move_with_retry(src, tmp)
        _move_with_retry(tmp, dst)
        return
    _move_with_retry(src, dst)


def _rmtree_readonly_safe(path: Path) -> None:
    import stat

    def _on_err(func, p, _exc_info):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            func(p)
        except OSError:
            pass

    shutil.rmtree(path, onerror=_on_err)


def copy_cfile_for_test(cfile: str | Path) -> Path:
    """Copy a C-File folder to Desktop/C-File Organizer Test Runs/<veteran> before scanning."""
    desk = get_desktop_dir()
    root = desk / DESKTOP_TEST_RUNS_DIR_NAME
    cfile_path = abspath_path(cfile)
    copy_dir = root / cfile_path.name
    copy_abs = abspath_path(copy_dir)

    if copy_abs == cfile_path or copy_abs in cfile_path.parents or cfile_path in copy_abs.parents:
        stamp = datetime.now().strftime("%H%M%S")
        copy_dir = root / f"{cfile_path.name}_test_{stamp}"
    elif copy_dir.exists():
        _rmtree_readonly_safe(copy_dir)

    root.mkdir(parents=True, exist_ok=True)
    delays = (0.5, 1.0, 2.0)
    last_exc: Exception | None = None
    for idx in range(len(delays) + 1):
        try:
            if copy_dir.exists():
                _rmtree_readonly_safe(copy_dir)
            shutil.copytree(
                cfile_path,
                copy_dir,
                symlinks=False,
                copy_function=shutil.copyfile,
                ignore_dangling_symlinks=True,
                ignore=shutil.ignore_patterns(".*", "~$*"),
            )
            return copy_dir
        except OSError as exc:
            last_exc = exc
            if idx < len(delays):
                time.sleep(delays[idx])
    if last_exc is not None:
        raise last_exc
    return copy_dir


def copy_plan_to_test_folder(
    eff: EffectivePlan,
    read_cache: ReadCache | None = None,
) -> Path:
    """Copy the C-File to Desktop/C-File Organizer Test Runs/<veteran> and remap plan paths."""
    cfile_path = abspath_path(eff.cfile)
    copy_dir = copy_cfile_for_test(cfile_path)

    def _remap(p: str) -> str:
        if not p:
            return p
        try:
            rel = abspath_path(p).relative_to(cfile_path)
            new_p = str(copy_dir / rel)
            if read_cache is not None:
                read_cache.remap_path(p, new_p)
            return new_p
        except ValueError:
            return p

    eff.cfile = str(copy_dir)
    for mv in eff.moves:
        mv.file_path = _remap(mv.file_path)
    for item in eff.skips + eff.stays + eff.for_second_pass:
        item.file_path = _remap(item.file_path)
    return copy_dir


def invoke_effective_plan(
    eff: EffectivePlan,
    read_cache: ReadCache | None = None,
) -> ExecResult:
    """Execute all moves and renames in an EffectivePlan."""
    res = ExecResult()
    cfile = eff.cfile

    for mv in eff.moves:
        src = Path(mv.file_path)
        try:
            if not src.is_file():
                raise FileNotFoundError("the file is no longer there")

            if mv.is_move and mv.target_folder != "NA":
                dest_dir = join_cfile_path(cfile, mv.target_folder)
                _create_missing_dirs(dest_dir, res.done)
            else:
                dest_dir = src.parent

            dst = dest_dir / mv.new_name
            if abspath_path(dst) == abspath_path(src) and dst.name == src.name:
                res.succeeded_row_ids.add(mv.row_id)
                res.remapped_paths[mv.row_id] = str(dst)
                continue

            _safe_move_or_rename(src, dst)
            action = "Move" if mv.is_move else "Rename"
            res.done.append(BatchEntry(action=action, from_path=str(src), to_path=str(dst)))
            res.succeeded_row_ids.add(mv.row_id)
            res.remapped_paths[mv.row_id] = str(dst)
            if read_cache is not None:
                read_cache.remap_path(src, dst)
        except Exception as exc:
            msg = str(exc)
            res.fails.append(f"{mv.name}: {msg}")
            res.failed_row_ids[mv.row_id] = msg

    return res


def invoke_review_items(
    cfile: str | Path,
    items: list[ReviewItem],
    read_cache: ReadCache | None = None,
) -> ExecResult:
    """Execute Second Pass ReviewItem rows (keyed by unique row_id)."""
    res = ExecResult()
    cfile_str = str(abspath_path(cfile))

    for item in items:
        if item.action == "SKIP":
            continue
        src = Path(item.file_path)
        try:
            if not src.is_file():
                raise FileNotFoundError("the file is no longer there")

            if item.target_folder and item.target_folder != "NA":
                dest_dir = join_cfile_path(cfile_str, item.target_folder)
                _create_missing_dirs(dest_dir, res.done)
            else:
                dest_dir = src.parent

            final_name = (
                item.new_name
                if item.new_name and item.new_name != "NA"
                else item.name
            )
            dst = dest_dir / final_name
            if abspath_path(dst) == abspath_path(src) and dst.name == src.name:
                res.succeeded_row_ids.add(item.row_id)
                res.remapped_paths[item.row_id] = str(dst)
                continue

            _safe_move_or_rename(src, dst)
            action = "Move" if abspath_path(dest_dir) != abspath_path(src.parent) else "Rename"
            res.done.append(BatchEntry(action=action, from_path=str(src), to_path=str(dst)))
            res.succeeded_row_ids.add(item.row_id)
            res.remapped_paths[item.row_id] = str(dst)
            if read_cache is not None:
                read_cache.remap_path(src, dst)
        except Exception as exc:
            msg = str(exc)
            res.fails.append(f"{item.name}: {msg}")
            res.failed_row_ids[item.row_id] = msg

    return res


def write_batch_log(cfile: str | Path, done: list[BatchEntry]) -> Path | None:
    """Write a microsecond-timestamped undo CSV log in local logs/."""
    if not done:
        return None
    logs_dir = get_logs_dir(create=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    log_path = logs_dir / f"batch_{stamp}.csv"
    with log_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["CFile", "Action", "From", "To"])
        writer.writeheader()
        for entry in done:
            writer.writerow(
                {
                    "CFile": str(cfile),
                    "Action": entry.action,
                    "From": entry.from_path,
                    "To": entry.to_path,
                }
            )
    return log_path


def get_last_batch() -> LastBatch | None:
    """Return the newest non-undone batch log on this machine, or None."""
    logs_dir = get_logs_dir(create=False)
    if not logs_dir.is_dir():
        return None
    candidates = sorted(
        (
            p
            for p in logs_dir.glob("batch_*.csv")
            if not p.stem.endswith("_undone")
        ),
        key=lambda p: p.name,
        reverse=True,
    )
    for f in candidates:
        try:
            with f.open("r", encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.DictReader(handle))
            if rows:
                when = datetime.fromtimestamp(f.stat().st_mtime)
                return LastBatch(
                    file_path=f,
                    cfile=rows[0].get("CFile", ""),
                    when=when,
                    rows=rows,
                )
        except OSError:
            continue
    return None


def _remove_dir_if_effectively_empty(folder: Path) -> None:
    """Remove folder if empty or containing only OS junk files (.DS_Store, Thumbs.db, desktop.ini)."""
    if not folder.is_dir():
        return
    entries = list(folder.iterdir())
    if all(e.is_file() and e.name.lower() in _OS_JUNK_FILES for e in entries):
        for e in entries:
            try:
                e.unlink()
            except OSError:
                pass
        try:
            folder.rmdir()
        except OSError:
            pass


def undo_batch(batch: LastBatch, read_cache: ReadCache | None = None) -> UndoResult:
    """Reverse a batch in opposite order of execution."""
    result = UndoResult()
    for row in reversed(batch.rows):
        action = row.get("Action", "")
        from_str = row.get("From", "")
        to_str = row.get("To", "")
        try:
            if action == "NewFolder":
                _remove_dir_if_effectively_empty(Path(to_str))
                continue
            src_now = Path(to_str)
            orig = Path(from_str)
            if not src_now.exists():
                raise FileNotFoundError("the file is no longer where the batch put it")
            orig.parent.mkdir(parents=True, exist_ok=True)
            _safe_move_or_rename(src_now, orig)
            if read_cache is not None:
                read_cache.remap_path(src_now, orig)
            result.undone += 1
        except Exception as exc:
            result.fails.append(f"{Path(to_str).name}: {exc}")

    if not result.fails:
        undone_path = batch.file_path.with_name(f"{batch.file_path.stem}_undone.csv")
        try:
            batch.file_path.rename(undone_path)
        except OSError:
            pass
    return result

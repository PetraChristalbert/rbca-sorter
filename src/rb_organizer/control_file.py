"""Control File flat-mirror sync with timestamp-preserving shutil.copy2."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from rb_organizer.sorting import abspath_path, find_subfolder

CONTROL_FOLDER_NAME = "Control File"
_MTIME_TOLERANCE_SECONDS = 2.0


@dataclass
class ControlSyncResult:
    folder: str
    total: int = 0
    copied: int = 0
    same: int = 0
    created: bool = False
    fails: list[str] = field(default_factory=list)


def get_control_folder(cfile: str | Path) -> Path:
    """Return the veteran's Control File folder path (sibling to the C-File)."""
    cfile_path = abspath_path(cfile)
    vet_dir = cfile_path.parent
    existing = find_subfolder(vet_dir, CONTROL_FOLDER_NAME)
    return existing if existing is not None else vet_dir / CONTROL_FOLDER_NAME


def _is_ignored_file(path: Path) -> bool:
    name_low = path.name.lower()
    return (
        name_low in ("desktop.ini", "thumbs.db")
        or path.name.startswith("~$")
        or path.name.startswith(".")
    )


def copy_to_control_file(
    cfile: str | Path,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> ControlSyncResult:
    """Copy every file in *cfile* flat into the sibling Control File folder."""
    cfile_path = abspath_path(cfile)
    dest = get_control_folder(cfile_path)
    created = False
    if not dest.is_dir():
        dest.mkdir(parents=True, exist_ok=True)
        created = True

    files = sorted(
        (
            p
            for p in cfile_path.rglob("*")
            if p.is_file() and not _is_ignored_file(p)
        ),
        key=lambda p: str(p).casefold(),
    )

    used: set[str] = set()
    res = ControlSyncResult(folder=str(dest), total=len(files), created=created)

    for idx, src in enumerate(files, start=1):
        if progress_cb is not None and (idx % 10 == 1 or idx == len(files)):
            progress_cb(idx, len(files), f"Copying to Control File ({idx} of {len(files)})...")

        candidate_name = src.name
        k = 2
        while candidate_name.casefold() in used:
            candidate_name = f"{src.stem} ({k}){src.suffix}"
            k += 1
        used.add(candidate_name.casefold())

        dst = dest / candidate_name
        try:
            if dst.is_file():
                src_stat = src.stat()
                dst_stat = dst.stat()
                if (
                    dst_stat.st_size == src_stat.st_size
                    and abs(dst_stat.st_mtime - src_stat.st_mtime) < _MTIME_TOLERANCE_SECONDS
                ):
                    res.same += 1
                    continue
            shutil.copy2(src, dst)
            res.copied += 1
        except Exception as exc:
            res.fails.append(f"{src.name}: {exc}")

    return res


def format_control_result(res: ControlSyncResult | None) -> str:
    """Format a human-readable summary of a Control File sync."""
    if res is None:
        return ""
    msg = f"Control File: {res.total} file(s) there now"
    if res.copied or res.same:
        msg += f" ({res.copied} copied, {res.same} already up to date)"
    if res.created:
        msg += " - the Control File folder was created"
    if res.fails:
        head = "\n".join(res.fails[:8])
        msg += f"\n{len(res.fails)} couldn't be copied:\n{head}"
    return msg

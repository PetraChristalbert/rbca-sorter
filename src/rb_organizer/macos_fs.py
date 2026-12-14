"""macOS Egnyte / FileProvider canonical path resolution and PyObjC helpers."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import threading
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlparse


def clean_pasted_path(raw: str | Path) -> str:
    """Clean a raw path or file:// URI without stripping legitimate trailing spaces."""
    if isinstance(raw, Path):
        return str(raw)
    s = str(raw).replace("\r", "").replace("\n", "")
    # Only strip leading whitespace or matching shell quotes (never strip trailing spaces!)
    s = s.lstrip()
    if len(s) >= 2 and ((s[0] == '"' and s[-1] == '"') or (s[0] == "'" and s[-1] == "'")):
        s = s[1:-1]
    if s.startswith("file://"):
        parsed = urlparse(s)
        s = unquote(parsed.path)
        if os.name == "nt" and len(s) >= 3 and s[0] == "/" and s[2] == ":":
            s = s[1:]
    # Handle backslash-escaped spaces from macOS Terminal/Finder paste (e.g. "2026\ Clients")
    if sys.platform != "win32" and "\\ " in s and not Path(s).exists():
        unescaped = s.replace("\\ ", " ")
        if Path(unescaped).exists() or unescaped.startswith("/Volumes/"):
            s = unescaped
    if s.startswith("~"):
        s = os.path.expanduser(s)
    return s


def _can_scandir(path: str) -> tuple[bool, int | None]:
    try:
        with os.scandir(path) as it:
            for _ in it:
                break
        return (True, None)
    except OSError as exc:
        return (False, exc.errno)


def _walk_canonical(raw_path: str) -> tuple[str | None, int | None]:
    """Walk segment-by-segment from deepest accessible ancestor matching NFC+casefold."""
    p = Path(os.path.abspath(raw_path))
    parts = p.parts
    if not parts:
        return (None, errno.ENOENT)

    # Find deepest ancestor that can be scandir'd
    deepest_idx = 0
    for i in range(len(parts), 0, -1):
        cand = str(Path(*parts[:i]))
        ok, _ = _can_scandir(cand)
        if ok:
            deepest_idx = i
            break
    if deepest_idx == 0:
        return (None, errno.ENOENT)

    cur = str(Path(*parts[:deepest_idx]))
    for seg in parts[deepest_idx:]:
        target_cf = unicodedata.normalize("NFC", seg).casefold()
        matched_path: str | None = None
        try:
            with os.scandir(cur) as entries:
                for entry in entries:
                    if unicodedata.normalize("NFC", entry.name).casefold() == target_cf:
                        matched_path = entry.path
                        break
        except OSError as exc:
            return (None, exc.errno)
        if matched_path is None:
            return (None, errno.ENOENT)
        cur = matched_path

    ok, err = _can_scandir(cur)
    return (cur, None) if ok else (None, err)


def resolve_accessible_path(raw: str | Path) -> tuple[Path | None, int | None]:
    """Resolve *raw* to an accessible directory Path, handling NFC/NFD, case, and Egnyte CloudStorage."""
    cleaned = clean_pasted_path(raw)
    if not cleaned:
        return (None, errno.ENOENT)

    # 1. Direct & Unicode-normalized probes
    candidates: list[str] = [cleaned]
    for form in ("NFC", "NFD"):
        norm = unicodedata.normalize(form, cleaned)
        if norm not in candidates:
            candidates.append(norm)

    last_err: int | None = None
    for cand in candidates:
        ok, err = _can_scandir(cand)
        if ok:
            return (Path(cand), None)
        if err is not None:
            last_err = err

    # 2. Segment-by-segment canonical walk from deepest accessible ancestor
    walked, err = _walk_canonical(cleaned)
    if walked is not None:
        return (Path(walked), None)
    if err is not None:
        last_err = err

    # 3. macOS Egnyte File Provider fallback (~/Library/CloudStorage/Egnyte-*)
    if sys.platform == "darwin" and cleaned.startswith("/Volumes/"):
        parts = Path(cleaned).parts  # ('/', 'Volumes', '<domain>', ...)
        if len(parts) >= 3:
            domain = parts[2]
            rel_parts = parts[3:]
            cloud_root = Path.home() / "Library" / "CloudStorage"
            if cloud_root.is_dir():
                try:
                    for entry in os.scandir(cloud_root):
                        if entry.is_dir() and domain.casefold() in entry.name.casefold():
                            alt = str(Path(entry.path, *rel_parts))
                            walked_alt, _ = _walk_canonical(alt)
                            if walked_alt is not None:
                                return (Path(walked_alt), None)
                except OSError:
                    pass

    return (None, last_err or errno.ENOENT)


def coordinate_folder_read(path: str | Path) -> None:
    """Trigger macOS NSFileCoordinator / CloudStorage hydration before scanning (no-op off macOS)."""
    if sys.platform != "darwin":
        return
    try:
        import Foundation  # type: ignore[import-not-found]
        import objc  # type: ignore[import-not-found]
    except ImportError:
        return

    with objc.autorelease_pool():
        try:
            url = Foundation.NSURL.fileURLWithPath_(str(path))
            fm = Foundation.NSFileManager.defaultManager()
            if hasattr(fm, "startDownloadingUbiquitousItemAtURL_error_"):
                fm.startDownloadingUbiquitousItemAtURL_error_(url, None)
            coord = Foundation.NSFileCoordinator.alloc().initWithFilePresenter_(None)
            coord.coordinateReadingItemAtURL_options_error_byAccessor_(
                url,
                0,
                None,
                lambda _u: None,
            )
        except Exception:
            pass


def pick_folder_macos_native(prompt: str = "Select C-File or Veteran Folder") -> str | None:
    """Open NSOpenPanel on AppKit main thread and return exact kernel fileSystemRepresentation."""
    if sys.platform != "darwin":
        return None
    try:
        import AppKit  # type: ignore[import-not-found]
        import objc  # type: ignore[import-not-found]
        from PyObjCTools import AppHelper  # type: ignore[import-not-found]
    except ImportError:
        return None

    result: dict[str, str | None] = {"path": None}
    done = threading.Event()

    def _run_panel() -> None:
        with objc.autorelease_pool():
            try:
                panel = AppKit.NSOpenPanel.openPanel()
                panel.setCanChooseFiles_(False)
                panel.setCanChooseDirectories_(True)
                panel.setAllowsMultipleSelection_(False)
                panel.setMessage_(prompt)
                if panel.runModal() == AppKit.NSModalResponseOK:
                    urls = panel.URLs()
                    if urls and len(urls) > 0:
                        fs_rep = urls[0].fileSystemRepresentation()
                        if fs_rep:
                            result["path"] = os.fsdecode(fs_rep)
            except Exception:
                pass
            finally:
                done.set()

    try:
        AppHelper.callAfter(_run_panel)
        done.wait(timeout=120.0)
    except Exception:
        return None
    return result["path"]


def get_active_finder_folder() -> str | None:
    """Return the POSIX path of the frontmost Finder window on macOS via osascript."""
    if sys.platform != "darwin":
        return None
    try:
        proc = subprocess.run(
            [
                "osascript",
                "-e",
                'tell application "Finder" to POSIX path of (insertion location as alias)',
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
        out = proc.stdout.rstrip("\r\n")
        return out if out else None
    except Exception:
        return None

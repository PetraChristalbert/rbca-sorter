"""7-day persistent PDF read cache with session path remapping and fast-pass isolation."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from rb_organizer.pdf_reader import (
    MIN_PAGE_ALPHA,
    alpha_count,
    get_engine_version,
    is_pdf_weak,
    read_pdf_pages,
)
from rb_organizer.platform_paths import get_logs_dir, get_read_cache_dir


@dataclass
class CachedPdf:
    """Cached page text and metadata for a single PDF document."""

    total: int
    pages: list[str] = field(default_factory=list)
    ocr_used: bool = False
    weak: bool = False

    def text(self, max_pages: int | None = None) -> str:
        """Return joined text of up to *max_pages* cached pages."""
        subset = self.pages if max_pages is None else self.pages[: max(0, max_pages)]
        return "\n".join(subset)


def _normalize_path_key(path: str | Path) -> str:
    """Normalize a file path for case-appropriate in-memory dictionary lookups."""
    return os.path.normcase(os.path.abspath(str(path)))


def compute_cache_key(
    path: str | Path,
    *,
    rotate: bool = False,
    engine_version: str | None = None,
) -> str | None:
    """Compute SHA-256 cache key for ``{name}|{size}|{mtime_ns}|{int(rotate)}|{engine_version}``."""
    pdf_path = Path(path)
    try:
        stat = pdf_path.stat()
    except OSError:
        return None
    ver = engine_version or get_engine_version()
    raw = f"{pdf_path.name}|{stat.st_size}|{stat.st_mtime_ns}|{int(rotate)}|{ver}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _has_any_weak_page(pages: list[str]) -> bool:
    """Return True if *pages* is empty or any page has fewer than 40 ASCII letters."""
    if not pages:
        return True
    return any(alpha_count(p) < MIN_PAGE_ALPHA for p in pages)


class ReadCache:
    """Thread-safe session and 7-day disk cache for extracted PDF text.

    - Disk entries are stored as JSON ``{total, pages, ocr_used}`` in ``read-cache/``.
    - Weak entries from ``fast_only=True`` runs are NEVER persisted to disk, preventing
      fast scans from poisoning subsequent full-OCR runs.
    - Session entries can be remapped via ``remap_path(old_path, new_path)`` after files
      are moved or renamed so "Show text the app read" continues working after First Pass.
    """

    def __init__(
        self,
        cache_dir: Path | None = None,
        engine_version: str | None = None,
    ) -> None:
        self._cache_dir = Path(cache_dir) if cache_dir is not None else get_read_cache_dir()
        self._engine_version = engine_version or get_engine_version()
        self._session: dict[str, CachedPdf] = {}
        self._lock = threading.RLock()

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir

    @property
    def engine_version(self) -> str:
        return self._engine_version

    @staticmethod
    def _session_key(path: str | Path, *, rotate: bool, fast_only: bool) -> str:
        norm = _normalize_path_key(path)
        prefix = "fast|" if fast_only else "full|"
        suffix = "|rot180" if rotate else ""
        return f"{prefix}{norm}{suffix}"

    def _disk_path(self, path: str | Path, *, rotate: bool) -> Path | None:
        key = compute_cache_key(path, rotate=rotate, engine_version=self._engine_version)
        if key is None:
            return None
        return self._cache_dir / f"{key}.json"

    def load_from_disk(self, path: str | Path, *, rotate: bool = False) -> CachedPdf | None:
        """Load a persisted JSON cache entry from disk if present and valid."""
        file_path = self._disk_path(path, rotate=rotate)
        if file_path is None or not file_path.is_file():
            return None
        try:
            payload = json.loads(file_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return None
            total = int(payload["total"])
            raw_pages = payload.get("pages", [])
            if not isinstance(raw_pages, list):
                return None
            pages = [str(p) for p in raw_pages]
            ocr_used = bool(payload.get("ocr_used", False))
            return CachedPdf(
                total=total,
                pages=pages,
                ocr_used=ocr_used,
                weak=is_pdf_weak(pages),
            )
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save_to_disk(
        self,
        path: str | Path,
        entry: CachedPdf,
        *,
        rotate: bool = False,
        fast_only: bool = False,
    ) -> bool:
        """Persist *entry* to disk, enforcing fast-pass cache isolation.

        Never writes weak entries (fewer than 40 ASCII letters) produced by
        ``fast_only=True`` runs so fast scans cannot poison later full-OCR runs.
        """
        if fast_only and (entry.weak or is_pdf_weak(entry.pages) or _has_any_weak_page(entry.pages)):
            return False

        file_path = self._disk_path(path, rotate=rotate)
        if file_path is None:
            return False

        data = {
            "total": int(entry.total),
            "pages": list(entry.pages),
            "ocr_used": bool(entry.ocr_used),
        }
        try:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            serialized = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            fd, tmp_name = tempfile.mkstemp(dir=str(self._cache_dir), suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(serialized)
                os.replace(tmp_name, file_path)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
            return True
        except OSError:
            return False

    def get_cached_only(self, path: str | Path, *, rotate_180: bool = False) -> CachedPdf | None:
        """Return an existing full session or disk cache entry without reading or OCR'ing."""
        full_key = self._session_key(path, rotate=rotate_180, fast_only=False)
        with self._lock:
            hit = self._session.get(full_key)
            if hit is not None:
                return hit

        disk_hit = self.load_from_disk(path, rotate=rotate_180)
        if disk_hit is not None:
            with self._lock:
                self._session[full_key] = disk_hit
            return disk_hit
        return None

    def get_pages(
        self,
        path: str | Path,
        max_pages: int,
        *,
        fast_only: bool = False,
        rotate_180: bool = False,
    ) -> CachedPdf:
        """Return cached or freshly read pages (up to *max_pages*) for *path*."""
        requested = max(0, int(max_pages))
        if rotate_180 and fast_only:
            return CachedPdf(total=0, pages=[], ocr_used=False, weak=True)

        full_key = self._session_key(path, rotate=rotate_180, fast_only=False)
        session_key = self._session_key(path, rotate=rotate_180, fast_only=fast_only)

        # 1. Check in-memory session cache (a full entry also satisfies fast_only requests).
        with self._lock:
            entry = self._session.get(full_key)
            if entry is None and fast_only:
                entry = self._session.get(session_key)

        # 2. Check disk cache (guaranteed non-poisoned: strong digital or full OCR).
        if entry is None:
            disk_entry = self.load_from_disk(path, rotate=rotate_180)
            if disk_entry is not None:
                entry = disk_entry
                with self._lock:
                    self._session[full_key] = disk_entry
                    if fast_only:
                        self._session[session_key] = disk_entry

        if entry is not None:
            needed = min(requested, entry.total) if entry.total >= 0 else requested
            if entry.total >= 0 and len(entry.pages) >= needed:
                return entry

        # 3. Read from PDF (outside self._lock so concurrent workers do not block).
        result = read_pdf_pages(
            path,
            requested,
            fast_only=fast_only,
            rotate_180=rotate_180,
        )
        cached = CachedPdf(
            total=result.total_pages,
            pages=list(result.pages),
            ocr_used=result.ocr_used,
            weak=result.weak or (fast_only and _has_any_weak_page(result.pages)),
        )

        with self._lock:
            self._session[session_key] = cached
            if not fast_only:
                self._session[full_key] = cached

        self.save_to_disk(path, cached, rotate=rotate_180, fast_only=fast_only)
        return cached

    def get_text(
        self,
        path: str | Path,
        max_pages: int,
        *,
        fast_only: bool = False,
        rotate_180: bool = False,
    ) -> str:
        """Return joined text for the first *max_pages* of *path*."""
        entry = self.get_pages(
            path,
            max_pages,
            fast_only=fast_only,
            rotate_180=rotate_180,
        )
        return entry.text(max_pages)

    def is_weak(self, path: str | Path) -> bool:
        """Return True if *path* was recorded as weak/scanned in the current session."""
        fast_key = self._session_key(path, rotate=False, fast_only=True)
        full_key = self._session_key(path, rotate=False, fast_only=False)
        with self._lock:
            fast_entry = self._session.get(fast_key)
            if fast_entry is not None:
                return fast_entry.weak or is_pdf_weak(fast_entry.pages)
            full_entry = self._session.get(full_key)
            if full_entry is not None:
                return full_entry.weak or is_pdf_weak(full_entry.pages)
        return False

    def remap_path(self, old_path: str | Path, new_path: str | Path) -> None:
        """Remap in-memory session cache entries when a file is moved or renamed."""
        with self._lock:
            for rotate in (False, True):
                for fast_only in (False, True):
                    old_key = self._session_key(old_path, rotate=rotate, fast_only=fast_only)
                    new_key = self._session_key(new_path, rotate=rotate, fast_only=fast_only)
                    if old_key == new_key:
                        continue
                    entry = self._session.pop(old_key, None)
                    if entry is not None:
                        self._session[new_key] = entry

    def get_read_text_report(self, path: str | Path) -> str | None:
        """Format everything the app read from *path* for 'Show text the app read'."""
        if not path:
            return None

        sections: list[tuple[CachedPdf, str]] = []
        with self._lock:
            full_entry = self._session.get(
                self._session_key(path, rotate=False, fast_only=False)
            )
            fast_entry = self._session.get(
                self._session_key(path, rotate=False, fast_only=True)
            )
            rot_entry = self._session.get(
                self._session_key(path, rotate=True, fast_only=False)
            )

        if full_entry is not None:
            sections.append((full_entry, ""))
        elif fast_entry is not None:
            sections.append((fast_entry, ""))
        else:
            disk_entry = self.load_from_disk(path, rotate=False)
            if disk_entry is not None:
                sections.append((disk_entry, ""))

        if rot_entry is not None:
            sections.append((rot_entry, " (read upside down)"))

        if not sections:
            return None

        lines: list[str] = []
        for entry, label_suffix in sections:
            for idx, page_text in enumerate(entry.pages, start=1):
                lines.append(f"========== Page {idx}{label_suffix} ==========")
                if page_text.strip():
                    lines.append(page_text)
                else:
                    lines.append("(no text found on this page)")
                lines.append("")

        return "\n".join(lines) if lines else None

    def clear_session(self) -> None:
        """Clear all in-memory session cache entries (disk cache is preserved)."""
        with self._lock:
            self._session.clear()


def purge_old_files(
    days: int = 7,
    *,
    logs_dir: Path | None = None,
    cache_dir: Path | None = None,
) -> int:
    """Delete files older than *days* days from ``logs/`` and ``read-cache/``.

    Returns the total number of deleted files.
    """
    cutoff = time.time() - (max(0, days) * 86400)
    removed = 0

    targets: list[tuple[Path, str]] = [
        (Path(logs_dir) if logs_dir is not None else get_logs_dir(create=False), "*.csv"),
        (Path(cache_dir) if cache_dir is not None else get_read_cache_dir(create=False), "*.json"),
    ]

    for directory, pattern in targets:
        if not directory.is_dir():
            continue
        try:
            entries = list(directory.glob(pattern))
        except OSError:
            continue
        for file_path in entries:
            if not file_path.is_file():
                continue
            try:
                if file_path.stat().st_mtime < cutoff:
                    file_path.unlink()
                    removed += 1
            except OSError:
                continue

    return removed

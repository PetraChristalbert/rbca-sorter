"""Thread-safe in-process PyMuPDF PDF reader with zero-setup OS OCR fallback."""

from __future__ import annotations

import re
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

try:
    import fitz  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - guarded for environments without PyMuPDF
    fitz = None  # type: ignore[assignment]

from rb_organizer import ocr_macos, ocr_windows

# PyMuPDF C context is NOT thread-safe across Python threads: serialize ALL fitz calls.
_FITZ_LOCK = threading.Lock()

_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")

MIN_PAGE_ALPHA = 40
OCR_RENDER_DPI = 250.0
OCR_MAX_DIMENSION = 2600.0
PDF_BASE_DPI = 72.0


@dataclass
class PdfReadResult:
    """Structured result of reading pages from a PDF document."""

    total_pages: int
    pages: list[str] = field(default_factory=list)
    ocr_used: bool = False
    weak: bool = False

    @property
    def text(self) -> str:
        """Join extracted page texts with newlines."""
        return "\n".join(self.pages)


def alpha_count(text: str) -> int:
    """Return the count of ASCII letters (A-Z, a-z) in *text*."""
    return len(_ASCII_LETTER_RE.findall(text)) if text else 0


def is_pdf_weak(pages: list[str]) -> bool:
    """Return True if total ASCII letters across all read pages is fewer than 40."""
    return sum(alpha_count(page) for page in pages) < MIN_PAGE_ALPHA


def is_ocr_available() -> bool:
    """Return True if the native OS OCR engine is available on this platform."""
    if sys.platform == "darwin":
        return ocr_macos.is_available()
    if sys.platform == "win32":
        return ocr_windows.is_available()
    return False


def get_engine_version() -> str:
    """Return an engine version identifier for read-cache key stability."""
    if sys.platform == "darwin":
        return "pymupdf+vision-v1"
    if sys.platform == "win32":
        return "pymupdf+winrt-v1"
    return "pymupdf-v1"


def _require_fitz():
    if fitz is None:
        raise RuntimeError(
            "PyMuPDF (pymupdf / fitz) is not installed and is required to read PDFs."
        )
    return fitz


def _run_os_ocr(png_bytes: bytes, *, allow_rotation_fallback: bool = True) -> str:
    """Dispatch PNG bytes to the native OS OCR adapter (called OUTSIDE _FITZ_LOCK)."""
    if sys.platform == "darwin":
        return ocr_macos.ocr_image_bytes(
            png_bytes,
            allow_rotation_fallback=allow_rotation_fallback,
        )
    if sys.platform == "win32":
        return ocr_windows.ocr_image_bytes(
            png_bytes,
            allow_rotation_fallback=allow_rotation_fallback,
        )
    raise RuntimeError(
        f"Zero-setup OS OCR is not supported on platform '{sys.platform}'. "
        "Supported platforms: macOS (Apple Vision) and Windows (WinRT OCR)."
    )


def _render_page_png_locked(doc, page_index: int, *, rotate_180: bool = False) -> bytes:
    """Render a single PDF page to PNG bytes at ~250 DPI clamped to 2600px max dimension.

    Caller MUST hold ``_FITZ_LOCK``.
    """
    fitz_mod = _require_fitz()
    page = doc.load_page(page_index)
    rect = page.rect
    scale = OCR_RENDER_DPI / PDF_BASE_DPI
    longest = max(float(rect.width), float(rect.height)) * scale
    if longest > OCR_MAX_DIMENSION and longest > 0:
        scale = scale * (OCR_MAX_DIMENSION / longest)

    matrix = fitz_mod.Matrix(scale, scale)
    if rotate_180:
        matrix = matrix.prerotate(180)

    pix = page.get_pixmap(matrix=matrix, alpha=False)
    try:
        return pix.tobytes("png")
    finally:
        pix = None


def _render_single_page_from_bytes(
    pdf_bytes: bytes,
    page_index: int,
    *,
    rotate_180: bool = False,
) -> bytes:
    """Open PDF bytes under ``_FITZ_LOCK``, render one page to PNG, and release the lock."""
    fitz_mod = _require_fitz()
    with _FITZ_LOCK:
        with fitz_mod.open(stream=pdf_bytes, filetype="pdf") as doc:
            return _render_page_png_locked(doc, page_index, rotate_180=rotate_180)


def read_pdf_pages(
    path: str | Path,
    max_pages: int,
    fast_only: bool = True,
    rotate_180: bool = False,
) -> PdfReadResult:
    """Read up to *max_pages* from a PDF in Fast Pass or Smart Pass mode.

    - Reads raw file bytes into memory first to avoid Egnyte / cloud-drive file locks.
    - Serializes all PyMuPDF calls behind ``_FITZ_LOCK`` and extracts embedded text
      in visual reading order via ``page.get_text("text", sort=True)``.
    - ``fast_only=True`` (Fast Pass): embedded text only; never invokes OS OCR.
    - ``fast_only=False`` (Smart Pass): extracts embedded text first; for any page with
      fewer than 40 ASCII letters (or when ``rotate_180=True``), renders to PNG at ~250 DPI
      (max 2600 px) under ``_FITZ_LOCK``, releases ``_FITZ_LOCK``, and runs OS OCR.
    """
    fitz_mod = _require_fitz()
    pdf_path = Path(path)

    # Egnyte locking guard: read entire file into memory before opening with PyMuPDF.
    data = pdf_path.read_bytes()

    pages: list[str] = []
    ocr_pngs: list[tuple[int, bytes]] = []

    with _FITZ_LOCK:
        with fitz_mod.open(stream=data, filetype="pdf") as doc:
            total_pages = len(doc)
            limit = min(max(0, int(max_pages)), total_pages)
            for idx in range(limit):
                page = doc.load_page(idx)
                text = page.get_text("text", sort=True) or ""
                pages.append(text)
                if not fast_only and (rotate_180 or alpha_count(text) < MIN_PAGE_ALPHA):
                    png_bytes = _render_page_png_locked(doc, idx, rotate_180=rotate_180)
                    ocr_pngs.append((idx, png_bytes))

    ocr_used = False
    if ocr_pngs:
        for idx, png_bytes in ocr_pngs:
            ocr_text = _run_os_ocr(
                png_bytes,
                allow_rotation_fallback=not rotate_180,
            )
            ocr_used = True
            if rotate_180:
                pages[idx] = ocr_text
            elif ocr_text.strip() and (
                not pages[idx].strip() or alpha_count(ocr_text) >= alpha_count(pages[idx])
            ):
                pages[idx] = ocr_text

    return PdfReadResult(
        total_pages=total_pages,
        pages=pages,
        ocr_used=ocr_used,
        weak=is_pdf_weak(pages),
    )


def read_pdf_page_indices(
    path: str | Path,
    indices: list[int],
    use_ocr: bool = True,
    rotate_180: bool = False,
) -> dict[int, str]:
    """Read specific 0-based page *indices* from a PDF (used for verification/review).

    Out-of-range indices are ignored. When ``use_ocr=True``, pages with fewer than
    40 ASCII letters of embedded text (or when ``rotate_180=True``) are OCR'd via the
    native OS OCR engine outside ``_FITZ_LOCK``.
    """
    fitz_mod = _require_fitz()
    if not indices:
        return {}

    pdf_path = Path(path)
    data = pdf_path.read_bytes()

    results: dict[int, str] = {}
    ocr_indices: list[int] = []
    unique_indices = list(dict.fromkeys(int(i) for i in indices))

    with _FITZ_LOCK:
        with fitz_mod.open(stream=data, filetype="pdf") as doc:
            total_pages = len(doc)
            for idx in unique_indices:
                if idx < 0 or idx >= total_pages:
                    continue
                page = doc.load_page(idx)
                text = page.get_text("text", sort=True) or ""
                results[idx] = text
                if use_ocr and (rotate_180 or alpha_count(text) < MIN_PAGE_ALPHA):
                    ocr_indices.append(idx)

    if use_ocr and ocr_indices:
        for idx in ocr_indices:
            png_bytes = _render_single_page_from_bytes(data, idx, rotate_180=rotate_180)
            ocr_text = _run_os_ocr(
                png_bytes,
                allow_rotation_fallback=not rotate_180,
            )
            if rotate_180:
                results[idx] = ocr_text
            elif ocr_text.strip() and (
                not results[idx].strip() or alpha_count(ocr_text) >= alpha_count(results[idx])
            ):
                results[idx] = ocr_text

    return results

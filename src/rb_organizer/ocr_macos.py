"""Zero-setup macOS OCR adapter powered by Apple Vision (VNRecognizeTextRequest)."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass

_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_WORD_RE = re.compile(r"\b[A-Za-z]{3,}\b")

MIN_ALPHA_THRESHOLD = 40

# CGImagePropertyOrientation values for Vision rotation fallback
_ORIENTATION_UP = 1
_ORIENTATION_DOWN = 3       # 180 deg
_ORIENTATION_RIGHT = 6      # 90 deg CW
_ORIENTATION_LEFT = 8       # 270 deg CW


class OcrUnavailableError(RuntimeError):
    """Raised when macOS Vision OCR cannot be initialized or executed."""


@dataclass(frozen=True)
class _TextBox:
    """Normalized observation entry with top-down Y coordinate."""

    text: str
    x: float
    y_from_top: float
    height: float


def _alpha_count(text: str) -> int:
    return len(_ASCII_LETTER_RE.findall(text)) if text else 0


def _text_score(text: str) -> tuple[int, int]:
    """Score OCR output by readable 3+ letter ASCII words, then total ASCII letters."""
    if not text:
        return (0, 0)
    return (len(_WORD_RE.findall(text)), _alpha_count(text))


def _sort_observations_visual_order(boxes: list[_TextBox]) -> str:
    """Sort Vision observations top-to-bottom with row-height bucketing, then left-to-right.

    Vision uses a bottom-left origin; ``y_from_top`` is ``1.0 - bbox.origin.y``.
    Observations whose vertical baselines fall within ``0.5 * row_height`` are grouped
    onto the same visual row and ordered by ``x`` before joining rows with ``\\n``.
    """
    if not boxes:
        return ""

    ordered = sorted(boxes, key=lambda b: (b.y_from_top, b.x))
    rows: list[list[_TextBox]] = []
    row_anchor_y: list[float] = []
    row_anchor_h: list[float] = []

    for box in ordered:
        placed = False
        if rows:
            tol = 0.5 * max(row_anchor_h[-1], box.height, 1e-4)
            if abs(box.y_from_top - row_anchor_y[-1]) <= tol:
                rows[-1].append(box)
                n = len(rows[-1])
                row_anchor_y[-1] = ((row_anchor_y[-1] * (n - 1)) + box.y_from_top) / n
                row_anchor_h[-1] = max(row_anchor_h[-1], box.height)
                placed = True
        if not placed:
            rows.append([box])
            row_anchor_y.append(box.y_from_top)
            row_anchor_h.append(box.height)

    lines: list[str] = []
    for row in rows:
        row.sort(key=lambda b: b.x)
        line = " ".join(part.text for part in row if part.text).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _import_vision_stack():
    """Import PyObjC Vision/Quartz/Foundation modules on demand."""
    if sys.platform != "darwin":
        raise OcrUnavailableError("Apple Vision OCR is only available on macOS.")
    try:
        import objc  # type: ignore[import-not-found]
        import Foundation  # type: ignore[import-not-found]
        import Quartz  # type: ignore[import-not-found]
        import Vision  # type: ignore[import-not-found]
    except ImportError as exc:
        raise OcrUnavailableError(
            "Apple Vision OCR frameworks (pyobjc-framework-Vision / pyobjc-framework-Quartz) "
            f"are not installed: {exc}"
        ) from exc
    return objc, Foundation, Quartz, Vision


def is_available() -> bool:
    """Return True if Apple Vision OCR is available on this machine."""
    if sys.platform != "darwin":
        return False
    try:
        _, _, _, Vision = _import_vision_stack()
        return (
            hasattr(Vision, "VNRecognizeTextRequest")
            and hasattr(Vision, "VNImageRequestHandler")
        )
    except Exception:
        return False


def _build_cg_image_from_png(png_bytes: bytes, Foundation, Quartz):
    """Create a Quartz CGImage from PNG bytes (falling back to ImageIO for other formats)."""
    provider = Quartz.CGDataProviderCreateWithData(None, png_bytes, len(png_bytes), None)
    if provider is not None:
        cg_image = Quartz.CGImageCreateWithPNGDataProvider(
            provider,
            None,
            True,
            Quartz.kCGRenderingIntentDefault,
        )
        if cg_image is not None:
            return cg_image

    ns_data = Foundation.NSData.dataWithBytes_length_(png_bytes, len(png_bytes))
    if ns_data is not None and hasattr(Quartz, "CGImageSourceCreateWithData"):
        source = Quartz.CGImageSourceCreateWithData(ns_data, None)
        if source is not None:
            cg_image = Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
            if cg_image is not None:
                return cg_image

    return None


def _recognize_once(
    png_bytes: bytes,
    orientation: int,
    objc,
    Foundation,
    Quartz,
    Vision,
) -> str:
    """Run a single Apple Vision text recognition pass inside an autorelease pool."""
    with objc.autorelease_pool():
        request = Vision.VNRecognizeTextRequest.alloc().init()
        request.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        request.setUsesLanguageCorrection_(True)
        if hasattr(request, "setRecognitionLanguages_"):
            try:
                request.setRecognitionLanguages_(["en-US"])
            except Exception:
                pass

        ns_data = Foundation.NSData.dataWithBytes_length_(png_bytes, len(png_bytes))
        if ns_data is None:
            return ""
        if orientation == _ORIENTATION_UP:
            handler = Vision.VNImageRequestHandler.alloc().initWithData_options_(
                ns_data,
                {},
            )
        else:
            handler = (
                Vision.VNImageRequestHandler.alloc()
                .initWithData_orientation_options_(ns_data, orientation, {})
            )

        success, error = handler.performRequests_error_([request], None)
        if not success:
            detail = str(error) if error is not None else "unknown Vision error"
            raise OcrUnavailableError(f"Apple Vision OCR request failed: {detail}")

        observations = request.results() or []
        boxes: list[_TextBox] = []
        for obs in observations:
            candidates = obs.topCandidates_(1)
            if not candidates:
                continue
            text = str(candidates[0].string()).strip()
            if not text:
                continue
            bbox = obs.boundingBox()
            x = float(bbox.origin.x)
            y_from_top = 1.0 - float(bbox.origin.y)
            height = float(bbox.size.height)
            boxes.append(_TextBox(text=text, x=x, y_from_top=y_from_top, height=height))

        return _sort_observations_visual_order(boxes)


def ocr_image_bytes(png_bytes: bytes, *, allow_rotation_fallback: bool = True) -> str:
    """Run Apple Vision OCR on PNG image bytes and return visual reading-order text.

    Every Vision pass is wrapped in ``objc.autorelease_pool()`` to prevent CGImage
    memory accumulation across multi-hundred-page C-Files.
    """
    if not png_bytes:
        return ""

    objc, Foundation, Quartz, Vision = _import_vision_stack()

    best_text = _recognize_once(
        png_bytes,
        _ORIENTATION_UP,
        objc,
        Foundation,
        Quartz,
        Vision,
    )
    if not allow_rotation_fallback or _alpha_count(best_text) >= MIN_ALPHA_THRESHOLD:
        return best_text

    best_score = _text_score(best_text)

    # Upside-down first (most common scanner feed mistake), then sideways orientations.
    for orientation in (_ORIENTATION_DOWN, _ORIENTATION_RIGHT, _ORIENTATION_LEFT):
        candidate = _recognize_once(
            png_bytes,
            orientation,
            objc,
            Foundation,
            Quartz,
            Vision,
        )
        score = _text_score(candidate)
        if score > best_score:
            best_text = candidate
            best_score = score
        if _alpha_count(best_text) >= MIN_ALPHA_THRESHOLD and orientation in (_ORIENTATION_DOWN, _ORIENTATION_RIGHT):
            break

    return best_text

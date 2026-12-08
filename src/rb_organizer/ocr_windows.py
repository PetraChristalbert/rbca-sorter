"""Zero-setup Windows OCR adapter powered by WinRT (Windows.Media.Ocr)."""

from __future__ import annotations

import asyncio
import re
import sys

_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_WORD_RE = re.compile(r"\b[A-Za-z]{3,}\b")

MIN_ALPHA_THRESHOLD = 40
DEFAULT_MAX_IMAGE_DIMENSION = 2600

WINDOWS_OCR_FIX_MESSAGE = (
    "Windows text recognition isn't available on this PC, so PDFs can't be read.\n\n"
    "Fix: Settings > Time & language > Language & region > English (United States) > "
    "Language options > make sure 'Optical character recognition' is installed. Then try again."
)


class OcrUnavailableError(RuntimeError):
    """Raised when Windows WinRT OCR is unavailable or missing language packs."""


def _alpha_count(text: str) -> int:
    return len(_ASCII_LETTER_RE.findall(text)) if text else 0


def _text_score(text: str) -> tuple[int, int]:
    """Score OCR output by readable 3+ letter ASCII words, then total ASCII letters."""
    if not text:
        return (0, 0)
    return (len(_WORD_RE.findall(text)), _alpha_count(text))


def _import_winrt_stack():
    """Import modular winrt-* packages on demand."""
    if sys.platform != "win32":
        raise OcrUnavailableError("Windows WinRT OCR is only available on Windows.")
    try:
        from winrt.windows.globalization import Language  # type: ignore[import-not-found]
        from winrt.windows.graphics.imaging import (  # type: ignore[import-not-found]
            BitmapAlphaMode,
            BitmapDecoder,
            BitmapEncoder,
            BitmapPixelFormat,
            BitmapRotation,
            BitmapTransform,
            ColorManagementMode,
            ExifOrientationMode,
            SoftwareBitmap,
        )
        from winrt.windows.media.ocr import OcrEngine  # type: ignore[import-not-found]
        from winrt.windows.storage.streams import (  # type: ignore[import-not-found]
            DataWriter,
            InMemoryRandomAccessStream,
        )
    except ImportError as exc:
        raise OcrUnavailableError(
            f"{WINDOWS_OCR_FIX_MESSAGE}\n\n(Missing Python WinRT package: {exc})"
        ) from exc

    return (
        Language,
        OcrEngine,
        BitmapAlphaMode,
        BitmapDecoder,
        BitmapEncoder,
        BitmapPixelFormat,
        BitmapRotation,
        BitmapTransform,
        ColorManagementMode,
        ExifOrientationMode,
        SoftwareBitmap,
        DataWriter,
        InMemoryRandomAccessStream,
    )


def _create_ocr_engine(Language, OcrEngine):
    """Initialize an English (en-US) WinRT OcrEngine with user-profile fallback."""
    engine = None
    try:
        engine = OcrEngine.try_create_from_language(Language("en-US"))
    except Exception:
        engine = None

    if engine is None:
        try:
            engine = OcrEngine.try_create_from_user_profile_languages()
        except Exception:
            engine = None

    if engine is None:
        raise OcrUnavailableError(WINDOWS_OCR_FIX_MESSAGE)
    return engine


def _get_max_dimension(OcrEngine) -> int:
    try:
        value = int(OcrEngine.max_image_dimension)
        return value if value > 0 else DEFAULT_MAX_IMAGE_DIMENSION
    except Exception:
        return DEFAULT_MAX_IMAGE_DIMENSION


def _resolve_rotation(BitmapRotation, degrees: int):
    """Resolve a BitmapRotation enum value safely across winrt package versions."""
    mapping = {
        0: ("NONE", 0),
        90: ("CLOCKWISE90_DEGREES", 1),
        180: ("CLOCKWISE180_DEGREES", 2),
        270: ("CLOCKWISE270_DEGREES", 3),
    }
    attr_name, numeric_val = mapping[degrees]
    enum_val = getattr(BitmapRotation, attr_name, None)
    if enum_val is not None:
        return enum_val
    return BitmapRotation(numeric_val)


def _safe_close(obj) -> None:
    if obj is None:
        return
    close = getattr(obj, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def is_available() -> bool:
    """Return True if Windows WinRT OCR is installed and an OcrEngine can be created."""
    if sys.platform != "win32":
        return False
    try:
        stack = _import_winrt_stack()
        Language, OcrEngine = stack[0], stack[1]
        _create_ocr_engine(Language, OcrEngine)
        return True
    except Exception:
        return False


async def _recognize_decoder_at_rotation(
    decoder,
    engine,
    degrees: int,
    max_dim: int,
    BitmapPixelFormat,
    BitmapAlphaMode,
    BitmapRotation,
    BitmapTransform,
    ExifOrientationMode,
    ColorManagementMode,
) -> str:
    """Decode, clamp to max_dim, rotate, and OCR a single orientation."""
    width = int(decoder.pixel_width)
    height = int(decoder.pixel_height)
    if width <= 0 or height <= 0:
        return ""

    transform = BitmapTransform()
    longest = max(width, height)
    if longest > max_dim:
        scale = max_dim / float(longest)
        transform.scaled_width = max(1, int(width * scale))
        transform.scaled_height = max(1, int(height * scale))
    transform.rotation = _resolve_rotation(BitmapRotation, degrees)

    bitmap = await decoder.get_software_bitmap_async(
        BitmapPixelFormat.BGRA8,
        BitmapAlphaMode.PREMULTIPLIED,
        transform,
        ExifOrientationMode.IGNORE_EXIF_ORIENTATION,
        ColorManagementMode.DO_NOT_COLOR_MANAGE,
    )
    try:
        result = await engine.recognize_async(bitmap)
        lines = [str(line.text) for line in result.lines if getattr(line, "text", None)]
        return "\n".join(lines)
    finally:
        _safe_close(bitmap)


async def _ocr_encoded_bytes_async(
    image_bytes: bytes,
    allow_rotation_fallback: bool,
    stack,
) -> str:
    """Decode encoded image bytes (PNG/JPEG/etc.) and run WinRT OCR with rotation fallback."""
    (
        Language,
        OcrEngine,
        BitmapAlphaMode,
        BitmapDecoder,
        _BitmapEncoder,
        BitmapPixelFormat,
        BitmapRotation,
        BitmapTransform,
        ColorManagementMode,
        ExifOrientationMode,
        _SoftwareBitmap,
        DataWriter,
        InMemoryRandomAccessStream,
    ) = stack

    engine = _create_ocr_engine(Language, OcrEngine)
    max_dim = _get_max_dimension(OcrEngine)

    stream = InMemoryRandomAccessStream()
    writer = None
    try:
        writer = DataWriter(stream)
        writer.write_bytes(image_bytes)
        await writer.store_async()
        await writer.flush_async()
        writer.detach_stream()
        _safe_close(writer)
        writer = None

        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)

        best_text = await _recognize_decoder_at_rotation(
            decoder,
            engine,
            0,
            max_dim,
            BitmapPixelFormat,
            BitmapAlphaMode,
            BitmapRotation,
            BitmapTransform,
            ExifOrientationMode,
            ColorManagementMode,
        )
        if not allow_rotation_fallback or _alpha_count(best_text) >= MIN_ALPHA_THRESHOLD:
            return best_text

        best_score = _text_score(best_text)

        # Retry at 180 deg first; if still < 40 ASCII letters, also try 90 and 270 deg.
        candidate_180 = await _recognize_decoder_at_rotation(
            decoder,
            engine,
            180,
            max_dim,
            BitmapPixelFormat,
            BitmapAlphaMode,
            BitmapRotation,
            BitmapTransform,
            ExifOrientationMode,
            ColorManagementMode,
        )
        score_180 = _text_score(candidate_180)
        if score_180 > best_score:
            best_text = candidate_180
            best_score = score_180

        if _alpha_count(best_text) < MIN_ALPHA_THRESHOLD:
            for degrees in (90, 270):
                candidate = await _recognize_decoder_at_rotation(
                    decoder,
                    engine,
                    degrees,
                    max_dim,
                    BitmapPixelFormat,
                    BitmapAlphaMode,
                    BitmapRotation,
                    BitmapTransform,
                    ExifOrientationMode,
                    ColorManagementMode,
                )
                score = _text_score(candidate)
                if score > best_score:
                    best_text = candidate
                    best_score = score
                if _alpha_count(best_text) >= MIN_ALPHA_THRESHOLD:
                    break

        return best_text
    finally:
        _safe_close(writer)
        _safe_close(stream)


async def _ocr_raw_pixels_async(
    pixel_bytes: bytes,
    width: int,
    height: int,
    is_bgra: bool,
    allow_rotation_fallback: bool,
    stack,
) -> str:
    """Encode raw RGBA/BGRA bytes into an in-memory PNG stream and run WinRT OCR."""
    (
        _Language,
        _OcrEngine,
        BitmapAlphaMode,
        _BitmapDecoder,
        BitmapEncoder,
        BitmapPixelFormat,
        _BitmapRotation,
        _BitmapTransform,
        _ColorManagementMode,
        _ExifOrientationMode,
        SoftwareBitmap,
        DataWriter,
        InMemoryRandomAccessStream,
    ) = stack

    stream = InMemoryRandomAccessStream()
    writer = None
    bitmap = None
    try:
        writer = DataWriter()
        writer.write_bytes(pixel_bytes)
        buf = writer.detach_buffer()
        _safe_close(writer)
        writer = None

        pixel_format = BitmapPixelFormat.BGRA8 if is_bgra else BitmapPixelFormat.RGBA8
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            buf,
            pixel_format,
            width,
            height,
            BitmapAlphaMode.PREMULTIPLIED,
        )

        encoder = await BitmapEncoder.create_async(BitmapEncoder.png_encoder_id, stream)
        encoder.set_software_bitmap(bitmap)
        await encoder.flush_async()
        _safe_close(bitmap)
        bitmap = None

        stream.seek(0)
        size = int(stream.size)
        reader_stream = stream.get_input_stream_at(0)
        from winrt.windows.storage.streams import DataReader  # type: ignore[import-not-found]

        reader = DataReader(reader_stream)
        try:
            await reader.load_async(size)
            png_buf = bytearray(size)
            reader.read_bytes(png_buf)
        finally:
            _safe_close(reader)

        return await _ocr_encoded_bytes_async(bytes(png_buf), allow_rotation_fallback, stack)
    finally:
        _safe_close(bitmap)
        _safe_close(writer)
        _safe_close(stream)


def _run_on_dedicated_loop(coro) -> str:
    """Execute a WinRT coroutine on a fresh per-call asyncio event loop."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        try:
            loop.run_until_complete(loop.shutdown_asyncgens())
        except Exception:
            pass
        loop.close()


def ocr_image_bytes(png_bytes: bytes, *, allow_rotation_fallback: bool = True) -> str:
    """Run Windows WinRT OCR on PNG image bytes on a dedicated asyncio event loop.

    Automatically clamps dimensions to ``OcrEngine.max_image_dimension`` (typically 2600 px)
    and retries 180 deg (then 90 deg / 270 deg) when fewer than 40 ASCII letters are found.
    """
    if not png_bytes:
        return ""
    stack = _import_winrt_stack()
    return _run_on_dedicated_loop(
        _ocr_encoded_bytes_async(png_bytes, allow_rotation_fallback, stack)
    )


def ocr_bitmap_bytes(
    pixel_bytes: bytes,
    width: int,
    height: int,
    *,
    is_bgra: bool = True,
    allow_rotation_fallback: bool = True,
) -> str:
    """Run Windows WinRT OCR on raw 32-bit BGRA or RGBA pixel bytes."""
    if not pixel_bytes or width <= 0 or height <= 0:
        return ""
    stack = _import_winrt_stack()
    return _run_on_dedicated_loop(
        _ocr_raw_pixels_async(
            pixel_bytes,
            width,
            height,
            is_bgra,
            allow_rotation_fallback,
            stack,
        )
    )

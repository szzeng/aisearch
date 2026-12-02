"""Orientation-normalised decoding and JPEG rendering (architecture §5.4).

Every input is normalised by its EXIF orientation *before* any resize, so the artifact
and every later coordinate/derived result share one upright pixel frame. The module never
modifies the original file; it only opens it for reading.

The format policy is explicit: a format this build has not verified is reported as
``FORMAT_UNSUPPORTED`` instead of being decoded opportunistically, and a file that is not
decodable at all is ``DECODE_FAILED``. Neither is turned into a blank placeholder.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageOps, UnidentifiedImageError

from photo_search.catalog.errors import (
    ACCESS_DENIED,
    DECODE_FAILED,
    FILE_READ_ERROR,
    FORMAT_UNSUPPORTED,
    SOURCE_FILE_MISSING,
    CatalogError,
)
from photo_search.media import heif, raw_arw, raw_cr2
from photo_search.media.contract import (
    refused_input_formats,
    supported_input_formats,
)

ORIENTATION_TAG = 0x0112
HEADER_BYTES = 32

#: JPEG-only DCT shortcut: when the stored image is at least this many times larger than
#: the target, Pillow decodes at a reduced scale, which bounds peak memory for very large
#: photos without ever decoding below the requested long edge.
_ISO_BMFF_BRANDS = {
    b"heic": "HEIF",
    b"heix": "HEIF",
    b"hevc": "HEIF",
    b"hevx": "HEIF",
    b"mif1": "HEIF",
    b"msf1": "HEIF",
    b"avif": "AVIF",
    b"avis": "AVIF",
    b"crx ": "RAW",
}
_MAGIC_FORMATS = (
    (b"\xff\xd8\xff", "JPEG"),
    (b"\x89PNG\r\n\x1a\n", "PNG"),
    (b"GIF87a", "GIF"),
    (b"GIF89a", "GIF"),
    (b"II*\x00", "TIFF"),
    (b"MM\x00*", "TIFF"),
    (b"IIRO", "TIFF"),
    (b"IIRS", "TIFF"),
    (b"IIU\x00", "TIFF"),
    (b"FUJIFILMCCD-RAW", "RAW"),
)


@dataclass(frozen=True)
class DecodedImage:
    """One decoded, orientation-normalised image plus its source facts."""

    image: Image.Image
    width: int
    height: int
    source_format: str
    orientation: int
    source_mode: str


def read_header(path: Path, *, size: int = HEADER_BYTES) -> bytes:
    """Read a bounded prefix of the file; used only to classify an unidentifiable file."""
    try:
        with path.open("rb") as stream:
            return stream.read(size)
    except PermissionError as error:
        raise _access_denied(path, error) from error
    except FileNotFoundError as error:
        raise _source_missing(path, error) from error
    except OSError as error:
        raise _read_error(path, error) from error


def sniff_format(header: bytes) -> str | None:
    """Best-effort label for a file Pillow refused to identify, or ``None``."""
    for magic, label in _MAGIC_FORMATS:
        if header.startswith(magic):
            return label
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP":
        return "WEBP"
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return _ISO_BMFF_BRANDS.get(header[8:12], "ISO-BMFF")
    if header.startswith(b"BM"):
        return "BMP"
    return None


def plugin_format_decision(pil_format: str | None) -> tuple[str, bool]:
    """Return ``(label, decodable)`` for a format Pillow already identified.

    The file name/extension is never consulted: policy follows the content Pillow
    reported. A format outside both lists is refused rather than decoded
    opportunistically, because its orientation/colour handling has not been verified.
    """
    label = str(pil_format or "").upper()
    if label in supported_input_formats():
        return label, True
    return (label or "UNKNOWN"), False


def load_normalized(
    path: Path, *, long_edge: int, jpeg_draft: bool = True, max_pixels: int | None = None
) -> DecodedImage:
    """Decode ``path``, apply its EXIF orientation and return the upright image.

    The returned image is fully loaded and owned by the caller, so the source file can be
    closed immediately and the image can be resized in place.
    """
    if path.suffix.lower() == ".arw":
        image, _, _ = raw_arw.decode(path, max_pixels=max_pixels)
        return DecodedImage(
            image=image, width=int(image.width), height=int(image.height),
            source_format="ARW", orientation=1, source_mode="RAW",
        )
    if raw_cr2.is_cr2(path):
        image, _, _ = raw_cr2.decode(path, max_pixels=max_pixels)
        return DecodedImage(
            image=image,
            width=int(image.width),
            height=int(image.height),
            source_format="CR2",
            orientation=1,
            source_mode="RAW",
        )
    # Pillow has no HEIF decoder; the single registration point is
    # :mod:`photo_search.media.heif` and it fails closed when the plugin is unavailable.
    heif.ensure_heif_support()
    try:
        with Image.open(path) as source:
            label, decodable = plugin_format_decision(source.format)
            if not decodable:
                raise _unsupported(label)
            if max_pixels is not None:
                declared_pixels = int(source.size[0]) * int(source.size[1])
                if declared_pixels > int(max_pixels):
                    raise CatalogError(
                        "FACE_INPUT_TOO_LARGE",
                        "the image declares more pixels than this bounded face path accepts",
                        details={"pixels": declared_pixels, "max_pixels": int(max_pixels)},
                    )
            if label == "JPEG" and jpeg_draft:
                # Must happen before ``exif_transpose`` loads the pixels.
                source.draft(source.mode, (long_edge, long_edge))
            # Restore the orientation pillow-heif cleared so HEIC is normalised by exactly
            # the same ``exif_transpose`` call as every other format.
            orientation = restore_recorded_orientation(source)
            if orientation is None:
                orientation = _read_orientation(source)
            upright = ImageOps.exif_transpose(source)
            try:
                upright.load()
            except BaseException:
                upright.close()
                raise
            width, height = upright.size
            mode = source.mode
    except CatalogError:
        raise
    except UnidentifiedImageError as error:
        # Pillow could not identify the file at all. Only a recognised-but-refused family
        # is a format statement; anything else (empty file, text, damaged header) is an
        # honest decode failure, never a silent "unsupported".
        # Only a family that is *recognised and refused* is a format statement. A decodable
        # format whose bytes are broken (a truncated HEIC, say) is an honest decode failure
        # and must never be reported as "this build does not support HEIC".
        sniffed = sniff_format(read_header(path))
        if sniffed is not None and sniffed in refused_input_formats():
            raise _unsupported(sniffed, path=str(path)) from error
        raise _decode_failed(path, f"cannot identify the file as an image: {error}") from error
    except Image.DecompressionBombError as error:
        raise _decode_failed(path, f"image exceeds the pixel safety limit: {error}") from error
    except MemoryError as error:
        raise _decode_failed(path, f"not enough memory to decode the image: {error}") from error
    except PermissionError as error:
        raise _access_denied(path, error) from error
    except FileNotFoundError as error:
        raise _source_missing(path, error) from error
    except OSError as error:
        raise _decode_failed(path, f"cannot decode the image: {error}") from error
    except Exception as error:
        # The whole point of this boundary is isolation: a malformed file must degrade
        # into one honest DECODE_FAILED record, never into a batch-wide crash. The
        # exception type stays in the message so a real bug remains visible.
        raise _decode_failed(
            path, f"cannot decode the image ({type(error).__name__}): {error}"
        ) from error
    return DecodedImage(
        image=upright,
        width=int(width),
        height=int(height),
        source_format=label,
        orientation=orientation,
        source_mode=mode,
    )


def read_normalized_dimensions(path: Path) -> tuple[int, int] | None:
    """Read an image's upright pixel dimensions from its header without decoding pixels."""
    if path.suffix.lower() == ".arw":
        return raw_arw.read_normalized_dimensions(path)
    if raw_cr2.is_cr2(path):
        return raw_cr2.read_normalized_dimensions(path)
    heif.ensure_heif_support()
    try:
        with Image.open(path) as source:
            _, decodable = plugin_format_decision(source.format)
            if not decodable:
                return None
            width, height = (int(value) for value in source.size)
            if width <= 0 or height <= 0:
                return None
            if read_orientation(source) in (5, 6, 7, 8):
                width, height = height, width
            return width, height
    except (Image.DecompressionBombError, OSError, SyntaxError, ValueError):
        return None


def render_jpeg(image: Image.Image, *, long_edge: int, quality: int) -> bytes:
    """Resize to the long-edge contract and encode JPEG. Never enlarges.

    ``image`` is consumed: it is the orientation-normalised image owned by the caller.
    """
    prepared = prepare_output_mode(image)
    try:
        prepared.thumbnail((long_edge, long_edge), Image.Resampling.LANCZOS)
        buffer = io.BytesIO()
        prepared.save(buffer, format="JPEG", quality=int(quality), optimize=False)
        return buffer.getvalue()
    finally:
        if prepared is not image:
            prepared.close()


def render_jpeg_from_source(
    image: Image.Image, *, long_edge: int, quality: int
) -> bytes:
    """Render one size without mutating the canonical decoded frame.

    This is used when one RAW decode feeds multiple media contracts. ``resize`` uses the
    same aspect rounding, Lanczos resampling, and Pillow reducing gap as ``thumbnail``;
    keeping the source intact lets each output be sampled directly from the canonical
    orientation-normalised frame, without a full-resolution image copy or a preview-sized
    intermediate.
    """
    prepared = prepare_output_mode(image)
    target = _thumbnail_size(prepared.size, long_edge)
    resized = target != prepared.size
    output = (
        prepared.resize(target, Image.Resampling.LANCZOS, reducing_gap=2.0)
        if resized
        else prepared
    )
    try:
        buffer = io.BytesIO()
        output.save(buffer, format="JPEG", quality=int(quality), optimize=False)
        return buffer.getvalue()
    finally:
        if resized:
            output.close()
        if prepared is not image:
            prepared.close()


def _thumbnail_size(size: tuple[int, int], long_edge: int) -> tuple[int, int]:
    """Pillow ``thumbnail``'s exact aspect-preserving target-size calculation."""
    width, height = (int(value) for value in size)
    bound = max(0, int(long_edge))
    if width <= bound and height <= bound:
        return width, height
    aspect = width / height
    x = y = bound
    if x / y >= aspect:
        value = y * aspect
        low, high = int(value // 1), int(-(-value // 1))
        x = max(min((low, high), key=lambda n: abs(aspect - n / y)), 1)
    else:
        value = x / aspect
        low, high = int(value // 1), int(-(-value // 1))
        y = max(min((low, high), key=lambda n: 0 if n == 0 else abs(aspect - x / n)), 1)
    return x, y


def prepare_output_mode(image: Image.Image) -> Image.Image:
    """Return an image whose mode JPEG can store, compositing transparency on white."""
    if image.mode in ("RGB", "L"):
        return image
    if image.mode in ("RGBA", "LA") or (
        image.mode == "P" and "transparency" in image.info
    ):
        rgba = image.convert("RGBA")
        try:
            canvas = Image.new("RGB", rgba.size, (255, 255, 255))
            try:
                with rgba.getchannel("A") as alpha:
                    canvas.paste(rgba, mask=alpha)
            except BaseException:
                canvas.close()
                raise
            return canvas
        finally:
            rgba.close()
    return image.convert("RGB")


def probe_capabilities() -> dict[str, object]:
    """Measured Pillow capabilities this build relies on (report evidence, not guesses)."""
    from PIL import features

    return {
        "pillow_version": getattr(Image, "__version__", "unknown"),
        "webp_save": bool(features.check("webp")),
        "libtiff_read": bool(features.check("libtiff")),
        "jpeg": bool(features.check("jpg")),
        "zlib": bool(features.check("zlib")),
        "exif_orientation_read": hasattr(ImageOps, "exif_transpose"),
        "exif_writer": hasattr(Image, "Exif"),
        "max_image_pixels": Image.MAX_IMAGE_PIXELS,
        "jpeg_draft_reduce": True,
        "cr2_runtime_available": raw_cr2.runtime_available(),
        "cr2_decode_metrics": raw_cr2.metrics(),
        "supported_input_formats": sorted(supported_input_formats()),
        "refused_input_formats": sorted(refused_input_formats()),
        "heif_support": heif.runtime_fact(),
    }


def read_orientation(source: Image.Image) -> int:
    """The EXIF orientation of an opened image, normalised to ``1..8`` (``1`` when unknown).

    Public because the P3-06 face crop has to measure the *orientation-normalised* size of
    an original from its header alone, and it must apply exactly the rule
    :func:`load_normalized` applies to the pixels.

    A HEIF image needs the second half of the rule: pillow-heif moves the orientation out of
    the EXIF block (it rewrites the tag to ``1`` and reports the removed value in
    ``info["original_orientation"]``), so the tag alone would claim "no rotation" for a
    portrait HEIC. The recorded value is the honest answer there and keeps this function in
    agreement with what :func:`load_normalized` publishes.
    """
    try:
        exif = source.getexif()
    except Exception:  # pragma: no cover - defensive: a broken EXIF block is not fatal
        return 1
    value = 1
    if exif:
        try:
            value = int(exif.get(ORIENTATION_TAG, 1))
        except (TypeError, ValueError):
            value = 1
    if not 1 <= value <= 8:
        value = 1
    if value != 1:
        return value
    recorded = heif.recorded_orientation(source)
    if recorded is None:
        return value
    # Only a HEIF whose container carries *no* irot/imir transform still needs the recorded
    # orientation applied; when libheif already rotated the pixels, the honest answer is 1.
    if heif.container_orientation_applied(source) is False:
        return recorded
    return value


def _read_orientation(source: Image.Image) -> int:
    return read_orientation(source)


def restore_recorded_orientation(source: Image.Image) -> int | None:
    """Put back the orientation pillow-heif removed, so one path normalises every format.

    Returns the effective orientation when the tag was restored, and ``None`` when this
    image needs no restoration: it is not a HEIF image, its container already carries the
    ``irot``/``imir`` transform libheif applied, or the container property list could not
    be read (the caller then reads the tag with :func:`read_orientation`).
    """
    recorded = heif.recorded_orientation(source)
    if recorded is None:
        return None
    if heif.container_orientation_applied(source) is not False:
        return None
    try:
        exif = source.getexif()
    except Exception:  # pragma: no cover - defensive
        return None
    if not exif:
        return None
    try:
        if int(exif.get(ORIENTATION_TAG, 1)) != 1:
            return None
    except (TypeError, ValueError):
        return None
    try:
        exif[ORIENTATION_TAG] = recorded
    except Exception:  # pragma: no cover - an unwritable EXIF block is not fatal
        return None
    return recorded


def _unsupported(label: str, *, path: str | None = None) -> CatalogError:
    details: dict[str, object] = {
        "format": label,
        "supported_formats": sorted(supported_input_formats()),
    }
    if path is not None:
        details["path"] = path
    return CatalogError(
        FORMAT_UNSUPPORTED,
        f"format {label} is not supported by this build yet",
        details=details,
    )


def _decode_failed(path: Path, message: str) -> CatalogError:
    return CatalogError(DECODE_FAILED, message, details={"path": str(path)})


def _access_denied(path: Path, error: OSError) -> CatalogError:
    return CatalogError(
        ACCESS_DENIED,
        f"access denied while reading {path}: {error}",
        details={"path": str(path)},
    )


def _source_missing(path: Path, error: OSError) -> CatalogError:
    return CatalogError(
        SOURCE_FILE_MISSING,
        f"the source file is no longer readable: {path}",
        details={"path": str(path)},
    )


def _read_error(path: Path, error: OSError) -> CatalogError:
    return CatalogError(
        FILE_READ_ERROR,
        f"cannot read {path}: {error}",
        details={"path": str(path)},
    )

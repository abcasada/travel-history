"""Re-encoding a basic photo (photos.md §16.1, D-220).

The worker decodes the upload (Pillow, pillow-heif for HEIC), turns it upright, converts it to
sRGB and writes two **new** WebP files from bare pixels: a display copy (longest edge 2048 px)
and a thumbnail (400 px). Nothing from the original file is carried over: no EXIF (GPS, camera
serial, maker notes), XMP, IPTC, comments, ICC profile or HEIC metadata boxes. Only the capture
time is read out first, for the database row. The original is deleted by the caller.

Memory stays bounded: the upload size is capped before this runs, the pixel count is checked from
the header before anything is decoded, and JPEGs are decoded at a reduced scale (DCT scaling)
when the full size isn't needed.
"""

from __future__ import annotations

import datetime as dt
import io
import re
import warnings
from dataclasses import dataclass
from pathlib import Path

import pillow_heif
from PIL import ExifTags, Image, ImageCms, UnidentifiedImageError

pillow_heif.register_heif_opener()

ACCEPTED_FORMATS = ("JPEG", "PNG", "WEBP", "HEIF")
DISPLAY_EDGE = 2048
THUMB_EDGE = 400
QUALITY = 82
# A JPEG may be up to this many times the pixel limit in its header: it is decoded at 1/2, 1/4
# or 1/8 scale, and the decoded size must still fit the limit.
JPEG_HEADER_FACTOR = 16

# What a WebP written from bare RGB pixels contains (simple format: one VP8 or VP8L chunk).
# Any other chunk (EXIF, XMP, ICCP, VP8X) would mean something leaked in.
CLEAN_WEBP_CHUNKS = frozenset({b"VP8 ", b"VP8L"})

ORIENTATION_TAG = 0x0112
DATETIME_ORIGINAL = 0x9003
OFFSET_TIME_ORIGINAL = 0x9011
TRANSPOSE = {
    2: Image.Transpose.FLIP_LEFT_RIGHT,
    3: Image.Transpose.ROTATE_180,
    4: Image.Transpose.FLIP_TOP_BOTTOM,
    5: Image.Transpose.TRANSPOSE,
    6: Image.Transpose.ROTATE_270,
    7: Image.Transpose.TRANSVERSE,
    8: Image.Transpose.ROTATE_90,
}
EXIF_DATETIME = re.compile(r"^\s*(\d{4}):(\d{2}):(\d{2})[ T](\d{2}):(\d{2}):(\d{2})")
EXIF_OFFSET = re.compile(r"^\s*([+-])(\d{2}):?(\d{2})\s*$")


class PhotoError(Exception):
    """The upload can't become a photo; the message is shown to the uploader."""


@dataclass(frozen=True)
class CaptureTime:
    local: dt.datetime  # naive wall-clock time as the camera recorded it
    offset: dt.timedelta | None  # OffsetTimeOriginal, when the camera wrote one


@dataclass(frozen=True)
class Processed:
    display: bytes
    thumb: bytes
    width: int
    height: int
    captured: CaptureTime | None


def capture_time(exif: Image.Exif) -> CaptureTime | None:
    """DateTimeOriginal (+ OffsetTimeOriginal) from the Exif sub-IFD; None if absent or bad."""
    try:
        sub = exif.get_ifd(ExifTags.IFD.Exif)
    except Exception:  # noqa: BLE001 (a broken IFD just means no capture time)
        return None
    raw = sub.get(DATETIME_ORIGINAL)
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", "replace")
    match = EXIF_DATETIME.match(raw) if isinstance(raw, str) else None
    if match is None:
        return None
    try:
        local = dt.datetime(*(int(part) for part in match.groups()))  # type: ignore[arg-type]
    except ValueError:  # 0000:00:00 00:00:00 and the like
        return None
    offset = None
    raw_offset = sub.get(OFFSET_TIME_ORIGINAL)
    if isinstance(raw_offset, bytes):
        raw_offset = raw_offset.decode("ascii", "replace")
    found = EXIF_OFFSET.match(raw_offset) if isinstance(raw_offset, str) else None
    if found:
        sign, hours, minutes = found.groups()
        delta = dt.timedelta(hours=int(hours), minutes=int(minutes))
        if delta <= dt.timedelta(hours=14):
            offset = -delta if sign == "-" else delta
    return CaptureTime(local, offset)


def _to_srgb(img: Image.Image, icc: bytes | None) -> Image.Image:
    """RGB pixels in sRGB. Transparency goes onto white; a colour profile is applied, not kept."""
    if img.mode in ("P", "PA"):
        img = img.convert("RGBA")
    if img.mode in ("RGBA", "LA", "RGBa", "La"):
        rgba = img.convert("RGBA")
        background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
        img = Image.alpha_composite(background, rgba)
    if icc:
        try:
            source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            converted = ImageCms.profileToProfile(
                img if img.mode != "RGBA" else img.convert("RGB"),
                source,
                ImageCms.createProfile("sRGB"),
                outputMode="RGB",
            )
            if converted is not None:
                return converted
        except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
            pass  # an unusable profile: fall back to the plain conversion
    if img.mode.startswith("I;16") or img.mode == "I":
        img = img.point(lambda value: value / 256).convert("L")
    return img.convert("RGB")


def _bare(img: Image.Image) -> Image.Image:
    """A new image from the pixels alone: no `info`, no EXIF, no profile."""
    return Image.frombytes("RGB", img.size, img.tobytes())


def _webp(img: Image.Image) -> bytes:
    buffer = io.BytesIO()
    img.save(buffer, format="WEBP", quality=QUALITY, method=4)
    data = buffer.getvalue()
    if webp_chunks(data) - CLEAN_WEBP_CHUNKS:
        raise PhotoError("the re-encoded photo wasn't clean")  # defence in depth; never expected
    return data


def webp_chunks(data: bytes) -> set[bytes]:
    """The RIFF chunk types in a WebP file (tests and the cleanliness check above)."""
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise PhotoError("not a WebP file")
    chunks, position = set(), 12
    while position + 8 <= len(data):
        kind = data[position : position + 4]
        size = int.from_bytes(data[position + 4 : position + 8], "little")
        chunks.add(kind)
        position += 8 + size + (size & 1)
    return chunks


def process(path: Path, max_pixels: int) -> Processed:
    """Decode the file at `path` and return the clean renditions (raises PhotoError)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            img = Image.open(path, formats=ACCEPTED_FORMATS)
    except Image.DecompressionBombError:
        raise PhotoError("the photo has too many pixels") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise PhotoError(
            "this file isn't a photo this app can read (JPEG, HEIC, PNG or WebP)"
        ) from None
    with img:
        width, height = img.size
        header_limit = max_pixels * (JPEG_HEADER_FACTOR if img.format == "JPEG" else 1)
        if width * height > header_limit:
            raise PhotoError("the photo has too many pixels")
        exif = img.getexif()
        captured = capture_time(exif)
        orientation = exif.get(ORIENTATION_TAG, 1)
        icc = img.info.get("icc_profile")
        if img.format == "JPEG" and max(width, height) > DISPLAY_EDGE:
            # Ask for the display size in the photo's own shape: the decoder then scales down
            # by the largest power of two that still leaves at least that many pixels.
            factor = DISPLAY_EDGE / max(width, height)
            img.draft("RGB", (max(1, round(width * factor)), max(1, round(height * factor))))
        if img.size[0] * img.size[1] > max_pixels:
            raise PhotoError("the photo has too many pixels")
        try:
            img.seek(0)
            img.load()
            if img.mode in ("P", "PA", "1") or img.mode.startswith("I"):
                img = _to_srgb(img, None if img.mode.startswith("I") else icc)  # type: ignore[assignment]
                icc = None
            img.thumbnail((DISPLAY_EDGE, DISPLAY_EDGE), Image.Resampling.LANCZOS)
            img = _to_srgb(img, icc)  # type: ignore[assignment]  # ImageFile -> Image
        except PhotoError:
            raise
        except (OSError, ValueError, SyntaxError, EOFError):
            raise PhotoError("the photo file is damaged or incomplete") from None
        if orientation in TRANSPOSE:
            img = img.transpose(TRANSPOSE[orientation])  # type: ignore[assignment]
        clean = _bare(img)
    thumb = clean.copy()
    thumb.thumbnail((THUMB_EDGE, THUMB_EDGE), Image.Resampling.LANCZOS)
    return Processed(
        display=_webp(clean),
        thumb=_webp(_bare(thumb)),
        width=clean.width,
        height=clean.height,
        captured=captured,
    )

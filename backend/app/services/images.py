"""Reading photo files: what they are and how big they show (TASK-6, TASK-8)."""

import io
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import imagehash
import pillow_heif
from PIL import Image, ImageOps, UnidentifiedImageError

pillow_heif.register_heif_opener()

# Pillow format name → the content type the file is stored with.
CONTENT_TYPES = {"JPEG": "image/jpeg", "PNG": "image/png", "HEIF": "image/heic"}
# EXIF orientations 5-8 turn the picture a quarter, swapping width and height.
ORIENTATION = 0x0112
QUARTER_TURNS = {5, 6, 7, 8}


@dataclass(frozen=True)
class ImageInfo:
    content_type: str
    width: int
    height: int


def inspect(data: bytes) -> ImageInfo | None:
    """The type and upright size, or None if this isn't a supported photo.

    Reads only the header; a file damaged further in fails in processing.
    """
    try:
        with Image.open(io.BytesIO(data)) as image:
            content_type = CONTENT_TYPES.get(image.format or "")
            if content_type is None:
                return None
            width, height = image.size
            if image.getexif().get(ORIENTATION) in QUARTER_TURNS:
                width, height = height, width
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError):
        return None
    if width <= 0 or height <= 0:
        return None
    return ImageInfo(content_type, width, height)


# --- Processing (TASK-8) -----------------------------------------------------

THUMBNAIL_EDGE = 512
EXIF_IFD, GPS_IFD = 0x8769, 0x8825
MAKE, MODEL, TAKEN, OFFSET = 0x010F, 0x0110, 0x9003, 0x9011
LAT_REF, LAT, LON_REF, LON = 1, 2, 3, 4


class UnreadablePhoto(Exception):
    """The file can't be decoded; trying again won't help."""


@dataclass(frozen=True)
class Processed:
    phash: str
    dhash: str
    taken_at: datetime | None
    latitude: float | None
    longitude: float | None
    camera_model: str | None
    thumbnail: bytes


def process(data: bytes) -> Processed:
    """Fingerprints and thumbnail of the upright photo, plus its EXIF facts."""
    try:
        with Image.open(io.BytesIO(data)) as image:
            exif = image.getexif()
            # JPEGs can decode at reduced size: plenty for hashing and thumbnails.
            image.draft("RGB", (THUMBNAIL_EDGE * 2, THUMBNAIL_EDGE * 2))
            upright = ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        raise UnreadablePhoto(str(error)) from error
    latitude, longitude = _gps(exif)
    return Processed(
        phash=str(imagehash.phash(upright)),
        dhash=str(imagehash.dhash(upright)),
        taken_at=_taken_at(exif),
        latitude=latitude,
        longitude=longitude,
        camera_model=_camera(exif),
        thumbnail=_thumbnail(upright),
    )


def _thumbnail(image: Image.Image) -> bytes:
    """Saved without EXIF, so no location travels with the thumbnail."""
    small = image.copy()
    small.thumbnail((THUMBNAIL_EDGE, THUMBNAIL_EDGE))
    out = io.BytesIO()
    small.save(out, format="JPEG", quality=85)
    return out.getvalue()


def _taken_at(exif: Image.Exif) -> datetime | None:
    """With no offset recorded, the clock time is kept as if it were UTC."""
    details = exif.get_ifd(EXIF_IFD)
    try:
        taken = datetime.strptime(
            str(details.get(TAKEN, "")).strip(), "%Y:%m:%d %H:%M:%S"
        )
    except ValueError:
        return None
    offset = _offset(details.get(OFFSET))
    if offset is None:
        return taken.replace(tzinfo=UTC)
    return taken.replace(tzinfo=offset).astimezone(UTC)


def _offset(value: object) -> timezone | None:
    text = str(value or "").strip()
    if len(text) != 6 or text[0] not in "+-" or text[3] != ":":
        return None
    try:
        hours, minutes = int(text[1:3]), int(text[4:6])
    except ValueError:
        return None
    if hours > 14 or minutes > 59:
        return None
    sign = -1 if text[0] == "-" else 1
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _gps(exif: Image.Exif) -> tuple[float | None, float | None]:
    """Both coordinates or neither; out-of-range values are dropped."""
    gps = exif.get_ifd(GPS_IFD)
    latitude = _degrees(gps.get(LAT), gps.get(LAT_REF), "S")
    longitude = _degrees(gps.get(LON), gps.get(LON_REF), "W")
    if latitude is None or longitude is None:
        return None, None
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None, None
    return latitude, longitude


def _degrees(value: object, ref: object, negative: str) -> float | None:
    try:
        d, m, s = (float(part) for part in value)  # type: ignore[union-attr]
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    result = d + m / 60 + s / 3600
    if not math.isfinite(result):
        return None
    return -result if str(ref).strip().upper() == negative else result


def _camera(exif: Image.Exif) -> str | None:
    make = str(exif.get(MAKE) or "").strip("\x00 ")
    model = str(exif.get(MODEL) or "").strip("\x00 ")
    if model and make and not model.lower().startswith(make.lower()):
        return f"{make} {model}"
    return model or make or None

"""Reading photo files: what they are and how big they show (TASK-6, TASK-8)."""

import io
from dataclasses import dataclass

import pillow_heif
from PIL import Image, UnidentifiedImageError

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

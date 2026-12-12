"""TASK-8: fingerprints, metadata and thumbnails read from photo files."""

import io
from datetime import UTC, datetime

import pytest
from conftest import image_bytes
from PIL import Image, ImageDraw

from app.services import images

# Tags: Make, Model in IFD0; DateTimeOriginal, OffsetTimeOriginal in Exif IFD.
MAKE, MODEL, TAKEN, OFFSET, ORIENTATION = 0x010F, 0x0110, 0x9003, 0x9011, 0x0112
LAT_REF, LAT, LON_REF, LON = 1, 2, 3, 4


def pattern(size: tuple[int, int] = (64, 32)) -> Image.Image:
    """A picture with structure, so fingerprints aren't all zeros."""
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, size[0] // 2, size[1] // 3), fill="black")
    draw.ellipse((size[0] // 2, size[1] // 2, size[0], size[1]), fill="blue")
    return image


def encode(
    image: Image.Image, fmt: str = "JPEG", exif: Image.Exif | None = None
) -> bytes:
    out = io.BytesIO()
    image.save(out, format=fmt, exif=(exif or Image.Exif()).tobytes(), quality=95)
    return out.getvalue()


def test_fingerprints_are_16_hex_digits_and_repeatable() -> None:
    data = encode(pattern())

    first, second = images.process(data), images.process(data)

    assert len(first.phash) == 16 and len(first.dhash) == 16
    int(first.phash, 16), int(first.dhash, 16)
    assert (first.phash, first.dhash) == (second.phash, second.dhash)


def test_fingerprints_are_of_the_upright_photo() -> None:
    """A photo stored sideways with an orientation tag hashes like the upright one."""
    upright = pattern((64, 32))
    exif = Image.Exif()
    exif[ORIENTATION] = 6  # shown turned 90° clockwise
    sideways = encode(upright.transpose(Image.Transpose.ROTATE_90), exif=exif)

    a, b = images.process(encode(upright)), images.process(sideways)

    assert hamming(a.phash, b.phash) <= 4
    assert hamming(a.dhash, b.dhash) <= 4


def hamming(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


def test_taken_at_with_offset_is_converted_to_utc() -> None:
    data = image_bytes(exif={TAKEN: "2026:06:01 14:30:05", OFFSET: "+02:00"})

    assert images.process(data).taken_at == datetime(2026, 6, 1, 12, 30, 5, tzinfo=UTC)


def test_taken_at_without_offset_is_stored_as_utc_clock_time() -> None:
    data = image_bytes(exif={TAKEN: "2026:06:01 14:30:05"})

    assert images.process(data).taken_at == datetime(2026, 6, 1, 14, 30, 5, tzinfo=UTC)


@pytest.mark.parametrize(
    "value", ["", "0000:00:00 00:00:00", "garbage", "2026:13:40 99:00:00"]
)
def test_unreadable_taken_at_is_left_empty(value: str) -> None:
    assert images.process(image_bytes(exif={TAKEN: value})).taken_at is None


def test_gps_north_east_is_positive() -> None:
    data = image_bytes(
        gps={
            LAT_REF: "N",
            LAT: (48.0, 51.0, 30.0),
            LON_REF: "E",
            LON: (2.0, 17.0, 40.2),
        }
    )

    result = images.process(data)

    assert result.latitude == pytest.approx(48.858333, abs=1e-5)
    assert result.longitude == pytest.approx(2.2945, abs=1e-5)


def test_gps_south_west_is_negative() -> None:
    data = image_bytes(
        gps={LAT_REF: "S", LAT: (33.0, 52.0, 0.0), LON_REF: "W", LON: (70.0, 30.0, 0.0)}
    )

    result = images.process(data)

    assert result.latitude == pytest.approx(-33.866667, abs=1e-5)
    assert result.longitude == pytest.approx(-70.5, abs=1e-5)


def test_out_of_range_gps_is_dropped() -> None:
    data = image_bytes(
        gps={LAT_REF: "N", LAT: (95.0, 0.0, 0.0), LON_REF: "E", LON: (10.0, 0.0, 0.0)}
    )

    result = images.process(data)

    assert (result.latitude, result.longitude) == (None, None)


def test_gps_with_only_one_coordinate_is_dropped() -> None:
    data = image_bytes(gps={LAT_REF: "N", LAT: (10.0, 0.0, 0.0)})

    result = images.process(data)

    assert (result.latitude, result.longitude) == (None, None)


def test_camera_is_make_and_model() -> None:
    data = image_bytes(exif={MAKE: "Apple", MODEL: "iPhone 15 Pro"})

    assert images.process(data).camera_model == "Apple iPhone 15 Pro"


def test_camera_model_that_already_names_the_make() -> None:
    data = image_bytes(exif={MAKE: "Canon", MODEL: "Canon EOS R6"})

    assert images.process(data).camera_model == "Canon EOS R6"


def test_photo_without_exif_has_no_metadata() -> None:
    result = images.process(encode(pattern(), fmt="PNG"))

    assert result.taken_at is None
    assert (result.latitude, result.longitude) == (None, None)
    assert result.camera_model is None


def test_thumbnail_is_an_upright_jpeg_at_most_512_px_without_metadata() -> None:
    exif = Image.Exif()
    exif[ORIENTATION] = 6
    exif.get_ifd(0x8825).update({LAT_REF: "N", LAT: (48.0, 51.0, 30.0)})
    data = encode(pattern((2000, 1000)), exif=exif)

    thumbnail = Image.open(io.BytesIO(images.process(data).thumbnail))

    assert thumbnail.format == "JPEG"
    assert thumbnail.size == (256, 512)  # turned upright, long edge 512
    assert dict(thumbnail.getexif()) == {}


def test_small_photo_is_not_enlarged() -> None:
    thumbnail = Image.open(
        io.BytesIO(images.process(encode(pattern((40, 20)))).thumbnail)
    )

    assert thumbnail.size == (40, 20)


def test_transparent_png_and_heic_are_processed() -> None:
    png = io.BytesIO()
    Image.new("RGBA", (40, 20), (255, 0, 0, 0)).save(png, format="PNG")
    heic = image_bytes(fmt="HEIF", exif={TAKEN: "2026:06:01 14:30:05"})

    assert images.process(png.getvalue()).thumbnail
    assert images.process(heic).taken_at == datetime(2026, 6, 1, 14, 30, 5, tzinfo=UTC)


def test_damaged_photo_raises_unreadable() -> None:
    data = encode(pattern((400, 200)))

    with pytest.raises(images.UnreadablePhoto):
        images.process(data[: len(data) // 2])


def test_rotated_heic_is_turned_once() -> None:
    """pillow-heif applies HEIC rotation itself and resets the EXIF tag to 1."""
    exif = Image.Exif()
    exif[ORIENTATION] = 6
    data = encode(Image.new("RGB", (40, 20), "red"), fmt="HEIF", exif=exif)

    thumbnail = Image.open(io.BytesIO(images.process(data).thumbnail))

    assert images.inspect(data).width == 20
    assert thumbnail.size == (20, 40)

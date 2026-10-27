import io

import pytest
from PIL import Image

from app.core.images import InvalidImageError, reencode
from tests.images import GPS_IFD, make_image


def _open(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_accepted_formats_become_metadata_free_webp(fmt: str) -> None:
    source = make_image(fmt, with_gps=True)
    assert _open(source).getexif()  # the input really carries EXIF, GPS included

    encoded = reencode(source)

    for data in (encoded.full, encoded.thumb):
        image = _open(data)
        assert image.format == "WEBP"
        assert not image.getexif()
        assert not image.getexif().get_ifd(GPS_IFD)
        assert "exif" not in image.info
        assert "icc_profile" not in image.info
        assert b"TestCam" not in data


def test_sizes_are_capped_and_aspect_kept() -> None:
    encoded = reencode(make_image(size=(3200, 1600)), full_side=1600, thumb_side=400)
    assert _open(encoded.full).size == (1600, 800)
    assert _open(encoded.thumb).size == (400, 200)
    # Small images are not enlarged.
    assert _open(reencode(make_image(size=(64, 32))).full).size == (64, 32)


def test_camera_rotation_is_applied_before_exif_is_dropped() -> None:
    # Orientation 6: the camera was turned 90 degrees, so viewers rotate the image upright.
    encoded = reencode(make_image(size=(64, 32), orientation=6))
    image = _open(encoded.full).convert("RGB")
    assert image.size == (32, 64)
    # Red was on the left; after the 90-degree clockwise turn it is on top.
    red, _, blue = image.getpixel((16, 5))  # type: ignore[misc]
    assert red > 150 > blue


@pytest.mark.parametrize(
    "data",
    [
        b"not an image at all",
        b"%PDF-1.7\n" + b"0" * 100,
        make_image("GIF"),
        make_image("BMP"),
        make_image("TIFF"),
        make_image("JPEG")[:200],  # truncated
    ],
    ids=["text", "pdf", "gif", "bmp", "tiff", "truncated-jpeg"],
)
def test_anything_else_is_refused(data: bytes) -> None:
    with pytest.raises(InvalidImageError):
        reencode(data)


# Pillow warns between its limit and twice its limit; our own check refuses those.
@pytest.mark.filterwarnings("ignore::PIL.Image.DecompressionBombWarning")
@pytest.mark.parametrize("size", [(9000, 5000), (10_000, 10_000)], ids=["45MP", "100MP"])
def test_decompression_bombs_are_refused(size: tuple[int, int]) -> None:
    # Single-colour PNGs: tiny on disk, tens of megapixels once decoded.
    out = io.BytesIO()
    Image.new("1", size).save(out, format="PNG")
    assert len(out.getvalue()) < 200_000
    with pytest.raises(InvalidImageError):
        reencode(out.getvalue())

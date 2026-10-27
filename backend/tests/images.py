"""Small generated images for upload tests."""

import io

from PIL import Image

# EXIF tag ids.
ORIENTATION = 0x0112
MAKE = 0x010F
GPS_IFD = 0x8825
GPS_LATITUDE = 2


def make_image(
    fmt: str = "JPEG",
    size: tuple[int, int] = (64, 32),
    *,
    orientation: int | None = None,
    with_gps: bool = False,
) -> bytes:
    """An image whose left half is red and right half blue, optionally with EXIF."""
    image = Image.new("RGB", size, (220, 30, 30))
    image.paste((30, 30, 220), (size[0] // 2, 0, size[0], size[1]))
    exif = Image.Exif()
    exif[MAKE] = "TestCam"
    if orientation is not None:
        exif[ORIENTATION] = orientation
    if with_gps:
        exif.get_ifd(GPS_IFD)[GPS_LATITUDE] = (17.0, 23.0, 6.0)
    out = io.BytesIO()
    image.save(out, format=fmt, exif=exif.tobytes())
    return out.getvalue()

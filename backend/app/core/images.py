"""Untrusted image uploads, re-encoded so only pixels survive.

Decoding and re-encoding drops EXIF (GPS position, camera serials), ICC profiles, comments and
anything appended after the image data. The format is decided by sniffing the bytes, never by
the file name or the content type the client declared.
"""

import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP"}
OUTPUT_CONTENT_TYPE = "image/webp"
# A tiny file can claim huge dimensions (a decompression bomb), so cap pixels before decoding.
MAX_PIXELS = 40_000_000
Image.MAX_IMAGE_PIXELS = MAX_PIXELS  # Pillow's own guard, as a backstop


class InvalidImageError(ValueError):
    pass


@dataclass(frozen=True)
class EncodedImage:
    full: bytes
    thumb: bytes


def _webp(image: Image.Image, longest_side: int) -> bytes:
    copy = image.copy()
    copy.thumbnail((longest_side, longest_side), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    # No exif=/icc_profile= arguments, so none is written.
    copy.save(out, format="WEBP", quality=82, method=4)
    return out.getvalue()


def reencode(data: bytes, *, full_side: int = 1600, thumb_side: int = 400) -> EncodedImage:
    """Validate an uploaded JPEG/PNG/WebP and return metadata-free WebP renditions."""
    try:
        # Only these decoders ever see the bytes; anything else fails to open.
        with Image.open(io.BytesIO(data), formats=sorted(ALLOWED_FORMATS)) as source:
            if source.format not in ALLOWED_FORMATS:
                raise InvalidImageError(f"{source.format} images aren't accepted")
            if source.width * source.height > MAX_PIXELS:
                raise InvalidImageError("The image has too many pixels")
            source.load()
            # Apply the camera's rotation before the EXIF that records it is dropped.
            upright = ImageOps.exif_transpose(source)
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError) as exc:
        raise InvalidImageError("Not a readable JPEG, PNG or WebP image") from exc

    has_alpha = upright.mode in ("RGBA", "LA") or "transparency" in upright.info
    pixels = upright.convert("RGBA" if has_alpha else "RGB")
    return EncodedImage(full=_webp(pixels, full_side), thumb=_webp(pixels, thumb_side))

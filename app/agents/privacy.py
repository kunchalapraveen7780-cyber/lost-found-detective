"""Render a redacted image or a safe placeholder."""

from functools import cache
from io import BytesIO
from math import ceil, floor

from PIL import Image, ImageDraw, ImageOps

from app.models import SensitiveRegion


def _png(image: Image.Image) -> bytes:
    """Encode pixels only, without retaining the original metadata."""
    output = BytesIO()
    clean = Image.new("RGB", image.size)
    clean.paste(image)
    clean.save(output, format="PNG")
    return output.getvalue()


@cache
def placeholder() -> bytes:
    """Generate a neutral image for withheld photo previews."""
    image = Image.new("RGB", (360, 220), "#e7edf1")
    ImageDraw.Draw(image).text((114, 106), "Photo withheld", fill="#24384b")
    return _png(image)


def public_copy(data: bytes, regions: list[SensitiveRegion] | None) -> bytes | None:
    """Create a metadata-free PNG whose sensitive regions are irreversibly blurred."""
    if regions is None:
        return None
    with Image.open(BytesIO(data), formats=["JPEG", "PNG"]) as source:
        image = ImageOps.exif_transpose(source).convert("RGB")
    image.thumbnail((1200, 1200))
    width, height = image.size
    for region in regions:
        padding = max(2, ceil(0.02 * max(width, height)))
        box = (
            max(0, floor(region.left * width) - padding),
            max(0, floor(region.top * height) - padding),
            min(width, ceil(region.right * width) + padding),
            min(height, ceil(region.bottom * height) + padding),
        )
        crop = image.crop(box)
        # A full-region box blur removes all detail inside the rectangle.
        flat = crop.resize((1, 1), Image.Resampling.BOX).resize(crop.size)
        image.paste(flat, box)
    return _png(image)

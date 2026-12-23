"""Rasterize an image to 1-bit label rows (black only in v1)."""

from __future__ import annotations

import io

from PIL import Image, ImageOps


def render_rows(
    image_bytes: bytes,
    width_px: int,
    height_px: int,
    *,
    rotate: int = 0,
    fit: str = "contain",
    threshold: int = 128,
    dither: bool = False,
) -> tuple[list[bytes], bytes]:
    """Return (packed rows MSB-first, preview PNG bytes)."""
    image = Image.open(io.BytesIO(image_bytes))
    image = ImageOps.exif_transpose(image)
    if rotate:
        image = image.rotate(-rotate, expand=True)
    # Flatten transparency onto white.
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        background = Image.new("RGBA", image.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, image)
    image = image.convert("L")

    if fit == "cover":
        image = ImageOps.fit(image, (width_px, height_px))
    elif fit == "stretch":
        image = image.resize((width_px, height_px))
    else:  # contain
        contained = ImageOps.contain(image, (width_px, height_px))
        canvas = Image.new("L", (width_px, height_px), 255)
        canvas.paste(
            contained,
            ((width_px - contained.width) // 2,
             (height_px - contained.height) // 2),
        )
        image = canvas

    if dither:
        mono = image.convert("1")  # Floyd-Steinberg
    else:
        mono = image.point(lambda p: 0 if p < threshold else 255).convert("1")

    preview = io.BytesIO()
    mono.convert("L").save(preview, format="PNG")

    pixels = mono.load()
    rows: list[bytes] = []
    stride = (width_px + 7) // 8
    for y in range(height_px):
        row = bytearray(stride)
        for x in range(width_px):
            if pixels[x, y] == 0:
                row[x // 8] |= 0x80 >> (x % 8)
        rows.append(bytes(row))
    return rows, preview.getvalue()

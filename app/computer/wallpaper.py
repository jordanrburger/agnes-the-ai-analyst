#!/usr/bin/env python3
import os
import sys

from PIL import Image, ImageDraw, ImageFont

BRAND_FILE = "/etc/agnes-computer/brand"
SIZE = (1280, 800)
PANEL_HEIGHT = 32
TOP = (27, 32, 46)
BOTTOM = (15, 18, 27)
INK = (232, 235, 242)
MUTED = (139, 147, 167)
ACCENT = (104, 134, 235)
FONT_DIR = "/usr/share/fonts/truetype/dejavu"
BRAND_MAX = 48


def brand():
    try:
        with open(BRAND_FILE, encoding="utf-8", errors="replace") as handle:
            line = handle.readline()
    except OSError:
        return ""
    return "".join(char for char in line if char.isprintable()).strip()[:BRAND_MAX]


def font(name, size):
    try:
        return ImageFont.truetype(os.path.join(FONT_DIR, name), size)
    except OSError:
        return ImageFont.load_default()


def fitted(draw, text, name, size, width):
    while size > 18:
        candidate = font(name, size)
        if draw.textlength(text, font=candidate) <= width:
            return candidate
        size -= 2
    return font(name, size)


def render(path):
    width, height = SIZE
    image = Image.new("RGB", SIZE, BOTTOM)
    draw = ImageDraw.Draw(image)
    for row in range(height):
        share = row / (height - 1)
        draw.line(
            [(0, row), (width, row)],
            fill=tuple(round(top + (bottom - top) * share) for top, bottom in zip(TOP, BOTTOM)),
        )

    middle = width // 2
    centre = (height - PANEL_HEIGHT) // 2
    screen = (middle - 60, centre - 150, middle + 60, centre - 70)
    draw.rounded_rectangle(screen, radius=10, outline=ACCENT, width=5)
    draw.line([(middle, centre - 68), (middle, centre - 48)], fill=ACCENT, width=5)
    draw.line([(middle - 34, centre - 46), (middle + 34, centre - 46)], fill=ACCENT, width=5)

    name = brand()
    title = f"{name} Computer" if name else "Computer"
    title_font = fitted(draw, title, "DejaVuSans-Bold.ttf", 46, width - 160)
    draw.text((middle, centre + 4), title, font=title_font, fill=INK, anchor="mm")
    draw.text(
        (middle, centre + 56),
        "Nothing is open on this screen yet",
        font=font("DejaVuSans.ttf", 18),
        fill=MUTED,
        anchor="mm",
    )

    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.{os.getpid()}.tmp"
    image.save(temporary, "PNG")
    os.replace(temporary, path)


if __name__ == "__main__":
    render(sys.argv[1])

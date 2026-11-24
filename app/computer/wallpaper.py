#!/usr/bin/env python3
import os
import subprocess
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
LATIN_END = 0x250


def brand():
    try:
        with open(BRAND_FILE, encoding="utf-8", errors="replace") as handle:
            line = handle.readline()
    except OSError:
        return ""
    return "".join(char for char in line if char.isprintable()).strip()[:BRAND_MAX]


def font(name, size):
    try:
        return ImageFont.truetype(name if os.path.isabs(name) else os.path.join(FONT_DIR, name), size)
    except OSError:
        return None


def covering(char):
    try:
        result = subprocess.run(
            ["fc-list", "-f", "%{file}\n", f":charset={ord(char):x}"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return sorted(
        (line for line in result.stdout.splitlines() if line),
        key=lambda file: (not file.startswith(FONT_DIR), "unifont" in file, "Bold" not in file, file),
    )


def runs(text, name, size):
    base = font(name, size) or ImageFont.load_default()
    made = {}
    files = {}
    out = []
    previous = None
    for char in text:
        if ord(char) < LATIN_END or char.isspace():
            file = None
        else:
            if char not in files:
                files[char] = covering(char)
            candidates = files[char]
            if previous in candidates:
                candidates = [previous]
            file = None
            for candidate in candidates:
                if candidate not in made:
                    made[candidate] = font(candidate, size)
                if made[candidate] is not None:
                    file = candidate
                    break
            if file is None:
                continue
            previous = file
        face = base if file is None else made[file]
        if char.isspace() and (not out or out[-1][1][-1].isspace()):
            continue
        if out and (out[-1][0] is face or (char.isspace() and file is None)):
            out[-1][1] += char
        else:
            out.append([face, char])
    return out


def fitted(draw, text, name, size, width):
    while True:
        parts = runs(text, name, size)
        total = sum(draw.textlength(chunk, font=face) for face, chunk in parts)
        if total <= width or size <= 18:
            return parts, total
        size -= 4


def draw_centred(draw, parts, total, middle, y, fill):
    x = middle - total / 2
    for face, chunk in parts:
        draw.text((x, y), chunk, font=face, fill=fill, anchor="lm")
        x += draw.textlength(chunk, font=face)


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
    parts, total = fitted(draw, title, "DejaVuSans-Bold.ttf", 46, width - 160)
    draw_centred(draw, parts, total, middle, centre + 4, INK)
    parts, total = fitted(draw, "Nothing is open on this screen yet", "DejaVuSans.ttf", 18, width - 160)
    draw_centred(draw, parts, total, middle, centre + 56, MUTED)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    temporary = f"{path}.{os.getpid()}.tmp"
    image.save(temporary, "PNG")
    os.replace(temporary, path)


if __name__ == "__main__":
    render(sys.argv[1])

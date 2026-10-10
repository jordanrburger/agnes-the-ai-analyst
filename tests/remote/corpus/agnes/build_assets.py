# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "reportlab>=4.2",
#     "pillow>=10.1",
# ]
# ///
from __future__ import annotations

import random
from pathlib import Path

from PIL import Image, ImageDraw
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent
SEED = 42
FIXED_PDF_DATE = "D:20260301000000+00'00'"

INK = (28, 36, 48)
ACCENT = (196, 92, 38)
PAPER = (246, 243, 236)
MUTED = (120, 128, 140)
GRID = (222, 218, 208)


def _bars(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], values: list[float], color) -> None:
    left, top, right, bottom = box
    width = (right - left) / len(values)
    peak = max(values)
    for i, value in enumerate(values):
        height = (bottom - top) * value / peak
        x0 = left + i * width + width * 0.18
        x1 = left + (i + 1) * width - width * 0.18
        draw.rectangle([x0, bottom - height, x1, bottom], fill=color)


def build_cover(path: Path) -> None:
    rng = random.Random(SEED)
    img = Image.new("RGB", (960, 540), PAPER)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 960, 96], fill=INK)
    draw.text((40, 34), "KESTREL TOOLKIT  |  NORTHWIND OUTFITTERS", fill=PAPER)
    for y in range(170, 470, 50):
        draw.line([80, y, 880, y], fill=GRID, width=1)
    values = [rng.uniform(40, 100) for _ in range(12)]
    _bars(draw, (80, 150, 880, 470), values, ACCENT)
    draw.text((80, 490), "Weekly KPIs - order audit - AGNX-7501", fill=MUTED)
    img.save(path, format="PNG", optimize=True)


def build_screenshot(path: Path) -> None:
    rng = random.Random(SEED + 1)
    img = Image.new("RGB", (1280, 800), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, 1280, 56], fill=INK)
    draw.text((24, 20), "Agnes  -  Northwind commerce dashboard", fill=PAPER)
    draw.rectangle([0, 56, 240, 800], fill=(238, 240, 244))
    for i, label in enumerate(["Overview", "Revenue", "Orders", "Support", "Funnel"]):
        draw.text((24, 90 + i * 36), label, fill=INK)
    for i, (label, value) in enumerate(
        [("Net revenue", "1,800,240.68 EUR"), ("AOV", "1,034.62 EUR"), ("CSAT", "3.87")]
    ):
        x = 280 + i * 320
        draw.rectangle([x, 88, x + 290, 188], outline=GRID, width=2)
        draw.text((x + 16, 104), label, fill=MUTED)
        draw.text((x + 16, 140), value, fill=INK)
    draw.rectangle([280, 220, 1240, 620], outline=GRID, width=2)
    values = [rng.uniform(20, 100) for _ in range(12)]
    _bars(draw, (310, 250, 1210, 590), values, ACCENT)
    draw.rectangle([280, 650, 1240, 740], fill=(253, 236, 234), outline=(214, 69, 65), width=2)
    draw.text(
        (300, 672), "Chart failed to refresh: query timed out after 30 s (issue ref AGNX-8101)", fill=(150, 30, 30)
    )
    img.save(path, format="PNG", optimize=True)


def build_guide_pdf(path: Path) -> None:
    pdf = canvas.Canvas(str(path), pagesize=A4, invariant=1, pageCompression=1)
    pdf.setTitle("Kestrel toolkit guide")
    pdf.setAuthor("Kestrel Analytics")
    pdf.setSubject("Store listing guide for the kestrel-toolkit plugin")
    pdf.setCreator("build_assets.py")
    pdf.setDateFormatter(lambda *_: FIXED_PDF_DATE)
    pages = [
        (
            "Kestrel toolkit guide",
            [
                "The Kestrel toolkit helps Northwind Outfitters analysts keep their weekly numbers honest.",
                "It ships one skill, order-audit, and one command, /weekly-kpis.",
                "Guide reference AGNX-7402.",
            ],
        ),
        (
            "Order audit",
            [
                "The order audit checks that order totals add up, that every order line has an order,",
                "that every payment has an order and that each returned order has one refunded payment.",
                "Run it before the month-end close on the third working day.",
            ],
        ),
        (
            "Weekly KPIs",
            [
                "The weekly summary covers net revenue, average order value, lead conversion rate,",
                "session bounce rate, ticket resolution rate and CSAT, each compared with the previous week.",
                "The digest ends with the line KPI digest AGNX-7302.",
            ],
        ),
    ]
    for title, lines in pages:
        pdf.setFont("Helvetica-Bold", 18)
        pdf.drawString(25 * mm, 270 * mm, title)
        pdf.setFont("Helvetica", 11)
        y = 255 * mm
        for line in lines:
            pdf.drawString(25 * mm, y, line)
            y -= 7 * mm
        pdf.showPage()
    pdf.save()


def main() -> None:
    build_cover(ROOT / "store" / "assets" / "cover.png")
    build_guide_pdf(ROOT / "store" / "assets" / "guide.pdf")
    build_screenshot(ROOT / "issues" / "screenshot.png")


if __name__ == "__main__":
    main()

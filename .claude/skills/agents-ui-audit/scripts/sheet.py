from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw


def main() -> None:
    parser = argparse.ArgumentParser(description="Contact sheet of a filmstrip directory, written as sheet.png in it.")
    parser.add_argument("dir", type=Path)
    parser.add_argument("cols", type=int, nargs="?", default=4)
    parser.add_argument("--scale", type=float, default=0.35)
    args = parser.parse_args()
    files = sorted(args.dir.glob("f*.png")) + [args.dir / "final.png"]
    images = [Image.open(f) for f in files if f.exists()]
    width, height = images[0].size
    tile_w, tile_h = int(width * args.scale), int(height * args.scale)
    rows = (len(images) + args.cols - 1) // args.cols
    sheet = Image.new("RGB", (args.cols * tile_w, rows * (tile_h + 18)), "white")
    draw = ImageDraw.Draw(sheet)
    for i, (image, path) in enumerate(zip(images, files, strict=False)):
        x, y = (i % args.cols) * tile_w, (i // args.cols) * (tile_h + 18)
        sheet.paste(image.resize((tile_w, tile_h)), (x, y + 18))
        draw.text((x + 4, y + 3), path.name, fill="black")
    out = args.dir / "sheet.png"
    sheet.save(out)
    print(out)


if __name__ == "__main__":
    main()

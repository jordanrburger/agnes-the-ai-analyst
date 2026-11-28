import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web"
OUT = ROOT / "app" / "web" / "static" / "img" / "agent-avatars"

ENTRY = """
import { createGelBot } from './src/patterns/gel/engine'
import { GEL_COLOR } from './src/patterns/gel/gelLook'
;(window as any).renderGel = (colour: string, shape: number, size: number) => {
  const [color, color2] = (GEL_COLOR as Record<string, [string, string]>)[colour]
  const bot = createGelBot({ color, color2, shape, state: 'idle', size, calm: true })
  const host = document.getElementById('host')!
  host.replaceChildren()
  if (!bot) return false
  host.appendChild(bot.el)
  return true
}
"""


def bundle(work: Path) -> None:
    entry = WEB / "_render_agent_avatars_entry.ts"
    entry.write_text(ENTRY)
    try:
        subprocess.run(
            [
                "node",
                "-e",
                "require(require.resolve('esbuild',{paths:[require.resolve('vite')]})).build({entryPoints:[process.argv[1]],bundle:true,format:'iife',outfile:process.argv[2]})",
                str(entry),
                str(work / "gel.js"),
            ],
            cwd=WEB,
            check=True,
        )
    finally:
        entry.unlink(missing_ok=True)
    (work / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><style>html,body{margin:0;background:transparent}</style>"
        '<span id=host style="display:inline-block"></span><script src="gel.js"></script>'
    )


def render(work: Path, size: int) -> int:
    from playwright.sync_api import sync_playwright

    from app.agent_avatar import GLASS_COLORS, GLASS_SHAPES

    OUT.mkdir(parents=True, exist_ok=True)
    count = 0
    with sync_playwright() as p:
        browser = p.chromium.launch(
            args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]
        )
        page = browser.new_page(viewport={"width": 200, "height": 200}, device_scale_factor=2)
        page.goto((work / "index.html").as_uri())
        for colour in GLASS_COLORS:
            for index, shape in enumerate(GLASS_SHAPES):
                if not page.evaluate(f"renderGel({json.dumps(colour)}, {index}, {size})"):
                    sys.exit("WebGL is not available in this browser")
                page.wait_for_timeout(400)
                page.locator("#host canvas").screenshot(path=str(OUT / f"{colour}-{shape}.png"), omit_background=True)
                count += 1
        browser.close()
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the email PNGs of every agent glass avatar look.")
    parser.add_argument("--size", type=int, default=48)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        bundle(work)
        print(f"{render(work, args.size)} avatars written to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()

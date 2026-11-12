from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

TOOL_NAME = "artifact_fonts"
TOOL_VERSION = 1

ROOT = Path(__file__).resolve().parents[1]
FONTS_DIR = ROOT / "app" / "web" / "static" / "artifacts" / "fonts"
MANIFEST_PATH = FONTS_DIR / "manifest.json"
CSS_PATH = FONTS_DIR / "fonts.css"
BASE_CSS_PATH = FONTS_DIR / "fonts-base.css"
TYPOGRAPHY_PATHS = (
    ROOT / "src" / "artifacts" / "typography.json",
    ROOT / "web" / "src" / "features" / "artifact-editor" / "typography.json",
)

ALLOWED_HOSTS = frozenset({"fonts.googleapis.com", "fonts.gstatic.com", "raw.githubusercontent.com"})
WOFF2_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
TIMEOUT_SECONDS = 20
ATTEMPTS = 3
MAX_CSS_BYTES = 1_000_000
MAX_FONT_BYTES = 1_500_000
MAX_LICENSE_BYTES = 100_000
PICKER_CATEGORIES = ("sans", "serif")
SUBSET_ORDER = ("latin", "latin-ext")
STATIC_FILES = ("fonts.css", "fonts-base.css", "manifest.json")


class FontError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise FontError(f"unexpected redirect to {newurl}")


_OPENER = urllib.request.build_opener(_NoRedirect)


def _json_bytes(data: Any) -> bytes:
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def load_manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def _http_get(url: str, limit: int, user_agent: str | None = None) -> bytes:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS:
        raise FontError(f"refusing to fetch {url}")
    headers = {"User-Agent": user_agent or f"{TOOL_NAME}/{TOOL_VERSION}"}
    last: Exception | None = None
    for attempt in range(ATTEMPTS):
        try:
            request = urllib.request.Request(url, headers=headers)
            with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
                data = response.read(limit + 1)
            if len(data) > limit:
                raise FontError(f"{url} is larger than {limit} bytes")
            return data
        except FontError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
            time.sleep(2**attempt)
    raise FontError(f"could not fetch {url}: {last}")


def css_url(sources: dict[str, Any], family: dict[str, Any]) -> str:
    request = family["request"]
    styles = request["styles"]
    weights = request["weights"]
    spans = (
        [f"{weights['range'][0]}..{weights['range'][1]}"] if "range" in weights else [str(v) for v in weights["static"]]
    )
    if "italic" in styles:
        tuples = [
            f"{0 if style == 'normal' else 1},{span}"
            for style in ("normal", "italic")
            if style in styles
            for span in spans
        ]
        axis = "ital,wght@" + ";".join(tuples)
    else:
        axis = "wght@" + ";".join(spans)
    name = urllib.parse.quote_plus(family["name"])
    return f"{sources['css_api']}?family={name}:{axis}&display=swap"


_BLOCK_RE = re.compile(r"/\*\s*([a-z-]+)\s*\*/\s*@font-face\s*\{(.*?)\}", re.DOTALL)


def _grab(pattern: str, body: str, subset: str) -> str:
    found = re.search(pattern, body)
    if not found:
        raise FontError(f"unparseable @font-face block for {subset}")
    return found.group(1).strip()


def parse_css(text: str) -> list[dict[str, str]]:
    return [
        {
            "subset": subset,
            "style": _grab(r"font-style:\s*([a-z]+)", body, subset),
            "weight": _grab(r"font-weight:\s*([0-9 ]+);", body, subset),
            "url": _grab(r"url\((https://[^)]+\.woff2)\)", body, subset),
            "unicode_range": _grab(r"unicode-range:\s*([^;]+);", body, subset),
        }
        for subset, body in _BLOCK_RE.findall(text)
    ]


def _face_sort(face: dict[str, Any]) -> tuple[str, int]:
    return (face["style"], SUBSET_ORDER.index(face["subset"]))


def fetch_family(manifest: dict[str, Any], key: str, stage: Path) -> dict[str, Any]:
    family = manifest["families"][key]
    request = family["request"]
    url = css_url(manifest["sources"], family)
    text = _http_get(url, MAX_CSS_BYTES, WOFF2_USER_AGENT).decode("utf-8")
    weights = request["weights"]
    if "range" in weights:
        label = f"{weights['range'][0]}-{weights['range'][1]}"
        expected_weights = [f"{weights['range'][0]} {weights['range'][1]}"]
    else:
        label = ""
        expected_weights = [str(v) for v in weights["static"]]
    wanted: dict[tuple[str, str, str], dict[str, str]] = {}
    for parsed in parse_css(text):
        if parsed["subset"] in request["subsets"]:
            wanted[(parsed["style"], parsed["subset"], parsed["weight"])] = parsed
    folder = stage / family["directory"]
    folder.mkdir(parents=True)
    faces: list[dict[str, Any]] = []
    for style in request["styles"]:
        for subset in request["subsets"]:
            for weight in expected_weights:
                source = wanted.get((style, subset, weight))
                if source is None:
                    raise FontError(f"{key}: missing {style} {weight} {subset} in the stylesheet")
                data = _http_get(source["url"], MAX_FONT_BYTES)
                if data[:4] != b"wOF2":
                    raise FontError(f"{key}: {source['url']} is not a woff2 file")
                name = f"{key}-{style}-{label or weight}-{subset}.woff2"
                (folder / name).write_bytes(data)
                faces.append(
                    {
                        "file": name,
                        "style": style,
                        "weight": weight,
                        "subset": subset,
                        "unicode_range": source["unicode_range"],
                        "url": source["url"],
                        "sha256": _sha256(data),
                    }
                )
    faces.sort(key=_face_sort)
    license_url = manifest["sources"]["license_base"] + request["license_path"]
    licence = _http_get(license_url, MAX_LICENSE_BYTES)
    if b"SIL OPEN FONT LICENSE" not in licence.upper() or b"Copyright" not in licence:
        raise FontError(f"{key}: {license_url} is not an OFL text with a copyright line")
    (folder / "OFL.txt").write_bytes(licence)
    return {
        "faces": faces,
        "license": {"file": "OFL.txt", "sha256": _sha256(licence), "url": license_url},
        "source": {
            "css_url": url,
            "fetched": datetime.datetime.now(datetime.UTC).date().isoformat(),
            "tool_version": TOOL_VERSION,
        },
    }


def fetch(keys: list[str]) -> None:
    manifest = load_manifest()
    targets = keys or [k for k, f in manifest["families"].items() if f.get("origin") == "google-fonts"]
    for key in targets:
        family = manifest["families"].get(key)
        if family is None or family.get("origin") != "google-fonts":
            raise FontError(f"{key} is not a downloadable family in the manifest")
    with tempfile.TemporaryDirectory(prefix="artifact-fonts-") as tmp:
        stage = Path(tmp)
        results = {key: fetch_family(manifest, key, stage) for key in targets}
        swapped: list[tuple[Path, Path | None]] = []
        files = [MANIFEST_PATH, *expected_outputs(manifest)]
        saved = {path: path.read_bytes() if path.exists() else None for path in files}
        try:
            for key, result in results.items():
                directory = manifest["families"][key]["directory"]
                target = FONTS_DIR / directory
                backup = target.with_name(target.name + ".bak")
                if backup.exists():
                    shutil.rmtree(backup)
                kept: Path | None = None
                if target.exists():
                    target.rename(backup)
                    kept = backup
                swapped.append((target, kept))
                shutil.move(str(stage / directory), str(target))
                manifest["families"][key].update(result)
            MANIFEST_PATH.write_bytes(_json_bytes(manifest))
            generate()
        except BaseException:
            for target, kept in reversed(swapped):
                if target.exists():
                    shutil.rmtree(target)
                if kept is not None:
                    kept.rename(target)
            for path, data in saved.items():
                if data is None:
                    path.unlink(missing_ok=True)
                else:
                    path.write_bytes(data)
            raise
        for _, kept in swapped:
            if kept is not None:
                shutil.rmtree(kept)


def _faces_for_css(family: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(
        family["faces"],
        key=lambda f: (
            (f["style"], -SUBSET_ORDER.index(f["subset"])) if f["subset"] in SUBSET_ORDER else (f["style"], 0)
        ),
    )


def build_css(manifest: dict[str, Any], base_only: bool = False) -> bytes:
    blocks = []
    for key in sorted(manifest["families"]):
        family = manifest["families"][key]
        if base_only and not family.get("base"):
            continue
        for face in _faces_for_css(family):
            blocks.append(
                "@font-face {\n"
                f"  font-family: '{family['name']}';\n"
                f"  font-style: {face['style']};\n"
                f"  font-weight: {face['weight']};\n"
                "  font-display: swap;\n"
                f"  src: url({family['directory']}/{face['file']}) format('woff2');\n"
                f"  unicode-range: {face['unicode_range']};\n"
                "}\n"
            )
    return "\n".join(blocks).encode("utf-8")


def build_typography(manifest: dict[str, Any], base: dict[str, Any]) -> bytes:
    out = {k: v for k, v in base.items() if k not in ("fonts", "families")}
    out["fonts"] = dict(manifest["fonts"])
    families = {}
    for key in sorted(manifest["families"]):
        family = manifest["families"][key]
        if family["category"] not in PICKER_CATEGORIES:
            continue
        families[key] = {
            "name": family["name"],
            "category": family["category"],
            "directory": family["directory"],
            "stack": family["stack"],
            "faces": [
                {
                    "file": f["file"],
                    "style": f["style"],
                    "weight": f["weight"],
                    "subset": f["subset"],
                    "unicode_range": f["unicode_range"],
                }
                for f in sorted(family["faces"], key=_face_sort)
            ],
        }
    out["families"] = families
    return _json_bytes(out)


def expected_outputs(manifest: dict[str, Any]) -> dict[Path, bytes]:
    base = json.loads(TYPOGRAPHY_PATHS[0].read_text(encoding="utf-8"))
    typography = build_typography(manifest, base)
    outputs = {CSS_PATH: build_css(manifest), BASE_CSS_PATH: build_css(manifest, base_only=True)}
    for path in TYPOGRAPHY_PATHS:
        outputs[path] = typography
    return outputs


def generate() -> None:
    for path, data in expected_outputs(load_manifest()).items():
        path.write_bytes(data)


def check() -> list[str]:
    problems: list[str] = []
    manifest = load_manifest()
    if manifest.get("tool", {}).get("version") != TOOL_VERSION:
        problems.append(f"manifest tool version is not {TOOL_VERSION}")
    names = {f["name"].casefold() for f in manifest["families"].values()}
    if len(names) != len(manifest["families"]):
        problems.append("two families share a name")
    for key, family in manifest["families"].items():
        folder = FONTS_DIR / family["directory"]
        if family["directory"] != key:
            problems.append(f"{key}: directory differs from the key")
        if not folder.is_dir():
            problems.append(f"{key}: folder is missing")
            continue
        expected = {f["file"] for f in family["faces"]} | {family["license"]["file"]}
        present = {p.name for p in folder.iterdir()}
        for extra in sorted(present - expected):
            problems.append(f"{key}: unlisted file {extra}")
        for name in sorted(expected - present):
            problems.append(f"{key}: missing file {name}")
        for face in family["faces"]:
            path = folder / face["file"]
            if path.is_file() and _sha256(path.read_bytes()) != face["sha256"]:
                problems.append(f"{key}: {face['file']} does not match its hash")
            if path.is_file() and path.read_bytes()[:4] != b"wOF2":
                problems.append(f"{key}: {face['file']} is not woff2")
        licence = folder / family["license"]["file"]
        if licence.is_file():
            text = licence.read_bytes()
            if _sha256(text) != family["license"]["sha256"]:
                problems.append(f"{key}: licence does not match its hash")
            if b"SIL OPEN FONT LICENSE" not in text.upper() or b"Copyright" not in text:
                problems.append(f"{key}: licence is not an OFL text with a copyright line")
    allowed_top = set(manifest["families"]) | set(STATIC_FILES)
    for entry in sorted(p.name for p in FONTS_DIR.iterdir()):
        if entry not in allowed_top:
            problems.append(f"unlisted entry {entry} in the fonts folder")
    for path, data in expected_outputs(manifest).items():
        if not path.is_file() or path.read_bytes() != data:
            problems.append(f"{path.relative_to(ROOT)} is not what the manifest generates; run generate")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=TOOL_NAME)
    sub = parser.add_subparsers(dest="mode")
    fetch_parser = sub.add_parser("fetch")
    fetch_parser.add_argument("--family", action="append", default=[])
    sub.add_parser("generate")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.check:
            problems = check()
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1 if problems else 0
        if args.mode == "fetch":
            fetch(args.family)
            return 0
        if args.mode == "generate":
            generate()
            return 0
    except FontError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

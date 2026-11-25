from __future__ import annotations

import logging
import shutil
from typing import Any

from src.artifacts.read_aloud import limit_blocks, speech_text, table_sentences

logger = logging.getLogger(__name__)

RENDER_TIMEOUT_MS = 30_000
CHROMIUM_CANDIDATES = ("chromium", "chromium-browser", "google-chrome")
_CSP = (
    "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'; "
    "img-src data:; font-src data:; script-src 'none'; connect-src 'none'; frame-src 'none'\">"
)
_EXTRACT = r"""
() => {
  const SKIP = new Set(["SCRIPT","STYLE","NOSCRIPT","TEMPLATE","SVG","HEAD","TITLE","IFRAME","OBJECT","CANVAS",
                        "BUTTON","SELECT","PRE","MATH","INPUT","TEXTAREA"]);
  const BLOCK = new Set(["P","DIV","SECTION","ARTICLE","HEADER","FOOTER","MAIN","ASIDE","LI","UL","OL","DL","DT","DD",
                         "H1","H2","H3","H4","H5","H6","BLOCKQUOTE","FIGURE","FIGCAPTION","BR","HR","DETAILS",
                         "SUMMARY","NAV","FORM","FIELDSET","LEGEND","CAPTION"]);
  const out = [];
  let current = [];
  const flush = () => { const t = current.join("").replace(/\s+/g, " ").trim(); current = []; if (t) out.push({text: t}); };
  const hidden = (el) => {
    if (el.hasAttribute("hidden") || el.getAttribute("aria-hidden") === "true") return true;
    const s = getComputedStyle(el);
    return s.display === "none" || s.visibility === "hidden" || s.visibility === "collapse";
  };
  const cellText = (el) => {
    const parts = [];
    const walk = (n) => {
      if (n.nodeType === 3) { parts.push(n.nodeValue); return; }
      if (n.nodeType !== 1 || SKIP.has(n.tagName) || hidden(n)) return;
      if (n.tagName === "IMG" && n.alt) { parts.push(" " + n.alt + " "); return; }
      for (const c of n.childNodes) walk(c);
      if (BLOCK.has(n.tagName)) parts.push(" ");
    };
    walk(el);
    return parts.join("").replace(/\s+/g, " ").trim();
  };
  const table = (el) => {
    flush();
    const cap = el.querySelector(":scope > caption");
    if (cap && !hidden(cap)) { const t = cellText(cap); if (t) out.push({text: t}); }
    const rows = [];
    for (const tr of el.querySelectorAll(":scope > tr, :scope > thead > tr, :scope > tbody > tr, :scope > tfoot > tr")) {
      if (hidden(tr) || (tr.parentElement !== el && hidden(tr.parentElement))) continue;
      const row = [];
      for (const cell of tr.children) {
        if (!["TD","TH"].includes(cell.tagName) || hidden(cell)) continue;
        row.push([cellText(cell), cell.tagName === "TH"]);
      }
      if (row.some(([t]) => t)) rows.push(row);
    }
    out.push({table: rows});
  };
  const walk = (n) => {
    if (n.nodeType === 3) { current.push(n.nodeValue); return; }
    if (n.nodeType !== 1) return;
    if (SKIP.has(n.tagName) || hidden(n)) return;
    if (n.tagName === "TABLE") { table(n); return; }
    if (n.tagName === "IMG") { if (n.alt) current.push(" " + n.alt + " "); return; }
    const block = BLOCK.has(n.tagName);
    if (block) flush();
    for (const c of n.childNodes) walk(c);
    if (block) flush();
  };
  if (document.body) walk(document.body);
  flush();
  return out;
}
"""


def _chromium() -> str | None:
    for name in CHROMIUM_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    return None


def _guarded(html: str) -> str:
    lowered = html.lower()
    index = lowered.find("<head")
    if index >= 0:
        close = lowered.find(">", index)
        if close >= 0:
            return html[: close + 1] + _CSP + html[close + 1 :]
    return _CSP + html


def _blocks(items: list[dict[str, Any]]) -> list[str]:
    blocks: list[str] = []
    for item in items:
        if "table" in item:
            blocks.extend(table_sentences([[(str(t), bool(h)) for t, h in row] for row in item["table"]]))
        elif item.get("text"):
            blocks.append(str(item["text"]))
    return blocks


def visible_text(html: str) -> tuple[list[str], bool, str]:
    executable = _chromium()
    if executable is None:
        blocks, truncated = speech_text(html)
        return blocks, truncated, "static"
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=executable,
                chromium_sandbox=True,
                args=["--disable-gpu", "--disable-dev-shm-usage"],
            )
            try:
                context = browser.new_context(java_script_enabled=False, offline=True)
                context.route("**/*", lambda route: route.abort())
                page = context.new_page()
                page.set_default_timeout(RENDER_TIMEOUT_MS)
                page.set_content(_guarded(html), wait_until="domcontentloaded")
                items = page.evaluate(_EXTRACT)
            finally:
                browser.close()
        blocks, truncated = limit_blocks(_blocks(items))
        return blocks, truncated, "rendered"
    except Exception:
        logger.warning("read-aloud: rendering the page failed, reading its HTML instead", exc_info=True)
        blocks, truncated = speech_text(html)
        return blocks, truncated, "static"

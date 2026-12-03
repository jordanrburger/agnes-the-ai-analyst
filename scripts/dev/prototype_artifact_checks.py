"""Checks the prototype verifier runs on the document around the prototype.

The document reads as a document (title, sections, the language switch when
there are two languages), the window renders the app, it expands to the
whole reader and returns by button and by keyboard, and the fixed defects
stay fixed: no account-change notice, no reader edit mode inside the
prototype, no success toast for a simulated write, and a read-only composer
that says why.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

EXPANDED = "() => document.documentElement.classList.contains('agnes-prototype-expanded')"
VIEWPORT = """() => {
  const stage = document.getElementById('agnes-prototype-stage')
  const box = stage.parentElement.getBoundingClientRect()
  return { width: Math.round(box.width), height: Math.round(box.height), inner: [innerWidth, innerHeight],
           transform: stage.style.transform, appText: (document.getElementById('agnes-spa')?.innerText || '').length }
}"""
DOCUMENT = """() => {
  const doc = document.getElementById('agnes-prototype-doc')
  const visible = (el) => el.getClientRects().length > 0
  return { title: doc?.querySelector('h1')?.innerText || '',
           sections: [...(doc?.querySelectorAll('h2') || [])].filter(visible).map((h) => h.innerText),
           textChars: (doc?.innerText || '').length,
           languages: [...document.querySelectorAll('[data-prototype-lang]')].map((b) => b.dataset.prototypeLang),
           notice: document.body.innerText.includes('opened as a different account') }
}"""
FOCUSED_EXPAND = "() => document.activeElement?.hasAttribute('data-prototype-expand') || false"
LOCKED_COMPOSERS = """() => [...document.querySelectorAll(
  '#agnes-prototype-stage textarea[aria-label="Message"], #agnes-prototype-stage textarea[placeholder^="Ask" i]')]
  .filter((box) => box.disabled || box.readOnly).map((box) => box.placeholder)"""
TOASTS = """() => [...document.querySelectorAll('#agnes-prototype-stage [data-sonner-toast]')]
  .map((toast) => ({ type: toast.getAttribute('data-type') || '', text: toast.innerText.slice(0, 160) }))"""
LATEST_MARK = (
    "() => document.querySelector('agnes-prototype-marks')?.shadowRoot?.querySelector('.latest')?.textContent || ''"
)
EDIT_MODE = "() => !!document.querySelector('#agnes-prototype-stage [data-agnes-edit]')"


def document_checks(page: Any, frame: Any, out: Path, label: str) -> dict[str, Any]:
    result: dict[str, Any] = {"document": frame.evaluate(DOCUMENT)}
    languages = result["document"]["languages"]
    for language in languages:
        frame.locator(f'[data-prototype-lang="{language}"]').click()
        page.wait_for_timeout(300)
        result[f"sections_{language}"] = frame.evaluate(DOCUMENT)["sections"]
        page.screenshot(path=str(out / f"{label}-document-{language}.png"))
    frame.locator("#agnes-prototype-window").scroll_into_view_if_needed()
    page.wait_for_timeout(500)
    result["window"] = frame.evaluate(VIEWPORT)
    page.screenshot(path=str(out / f"{label}-window.png"))
    frame.locator("[data-prototype-expand]").click()
    page.wait_for_timeout(600)
    expanded = frame.evaluate(VIEWPORT)
    result["expand_button"] = frame.evaluate(EXPANDED) and expanded["width"] == expanded["inner"][0]
    page.screenshot(path=str(out / f"{label}-expanded.png"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    result["escape_returns"] = not frame.evaluate(EXPANDED)
    result["focus_back_on_expand"] = frame.evaluate(FOCUSED_EXPAND)
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    result["enter_expands"] = frame.evaluate(EXPANDED)
    frame.locator("agnes-prototype-marks .back").click()
    page.wait_for_timeout(500)
    result["back_button_returns"] = not frame.evaluate(EXPANDED)
    result["passed"] = all(
        (
            result["document"]["title"],
            result["document"]["textChars"] > 200,
            not result["document"]["notice"],
            result["window"]["appText"] > 40,
            result["expand_button"],
            result["escape_returns"],
            result["enter_expands"],
            result["back_button_returns"],
        )
    )
    return result


def expand(page: Any, frame: Any) -> None:
    if not frame.evaluate(EXPANDED):
        frame.locator("[data-prototype-expand]").click()
        page.wait_for_timeout(600)


IN_VIEW_TEXT = """() => {
  const fits = (el) => { const r = el.getBoundingClientRect(); return r.width > 0 && r.top > 80 && r.bottom < innerHeight - 80 }
  const target = [...document.querySelectorAll('#agnes-spa h1, #agnes-spa h2, #agnes-spa p, #agnes-spa span')]
    .find((el) => el.textContent.trim().length > 3 && !el.closest('a, button') && fits(el))
  if (target) target.setAttribute('data-prototype-check', 'text')
  return !!target
}"""


def edit_mode_check(page: Any, frame: Any) -> dict[str, Any]:
    clicked = False
    if frame.evaluate(IN_VIEW_TEXT):
        try:
            frame.locator('[data-prototype-check="text"]').first.click(timeout=5000)
            clicked = True
        except Exception:
            clicked = False
        page.wait_for_timeout(600)
    return {
        "clicked_text": clicked,
        "stage_contenteditable": frame.evaluate(
            "() => document.getElementById('agnes-prototype-stage').getAttribute('contenteditable')"
        ),
        "edit_field_in_prototype": frame.evaluate(EDIT_MODE),
    }


def simulated_success_check(page: Any, frame: Any, out: Path, label: str, go: Any) -> dict[str, Any]:
    go("/inbox")
    page.wait_for_timeout(1500)
    done = frame.locator("#agnes-spa button", has_text="Done").first
    if not done.count():
        return {"clicked": False, "passed": None}
    done.click()
    page.wait_for_timeout(2500)
    page.screenshot(path=str(out / f"{label}-inbox-done.png"))
    toasts = frame.evaluate(TOASTS)
    mark = frame.evaluate(LATEST_MARK)
    return {
        "clicked": True,
        "toasts": toasts,
        "mark": mark,
        "passed": not any(toast["type"] == "success" or "Undo" in toast["text"] for toast in toasts),
    }


def locked_composers(frame: Any) -> list[str]:
    found: list[str] = frame.evaluate(LOCKED_COMPOSERS)
    return found

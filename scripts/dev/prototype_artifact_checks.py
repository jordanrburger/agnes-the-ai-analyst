from __future__ import annotations

import json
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
LAYOUT = """() => {
  const stage = document.getElementById('agnes-prototype-stage')
  let tagged = [...stage.querySelectorAll('[data-prototype-layout]')]
  if (!tagged.length) {
    tagged = [...stage.querySelectorAll('#agnes-spa *')].filter((el) => {
      const box = el.getBoundingClientRect()
      return box.width > 40 && box.height > 16 && box.top < stage.clientHeight
    }).slice(0, 400)
    tagged.forEach((el, index) => el.setAttribute('data-prototype-layout', String(index)))
  }
  return Object.fromEntries(tagged.map((el) => {
    const box = el.getBoundingClientRect()
    return [el.dataset.prototypeLayout, [box.left, box.top, box.width, box.height].map(Math.round)]
  }))
}"""
CHROME = """() => {
  const real = window.agnesPrototypeRealRect || ((el) => el.getBoundingClientRect())
  const view = real(document.querySelector('#agnes-prototype-window .pa-viewport'))
  const bar = real(document.querySelector('#agnes-prototype-window .pa-bar'))
  const marks = document.querySelector('agnes-prototype-marks')
  const toggle = marks?.shadowRoot?.querySelector('.toggle')
  const expand = document.querySelector('[data-prototype-expand] [data-expand-word]')
  return { bar_clear_of_app: bar.bottom <= view.top + 0.5,
           marks_in_bar: !!marks && !!marks.closest('.pa-bar'),
           chrome_in_app: !!document.querySelector('#agnes-prototype-stage agnes-prototype-marks'),
           toggle: toggle?.textContent || '', expand: expand?.textContent || '' }
}"""
LAYOUT_SLACK_PX = 2
CZECH_CHROME = ("Co je simulované", "Zvětšit")
NOT_SENT = ("Not sent: simulated in this prototype", "Neodesláno: v prototypu simulované")


READY = """() => {
  const stage = document.getElementById('agnes-prototype-stage')
  return !!stage && stage.style.transform !== '' && (document.getElementById('agnes-spa')?.innerText || '').length > 40
}"""


def document_checks(page: Any, frame: Any, out: Path, label: str) -> dict[str, Any]:
    frame.wait_for_function(READY, timeout=90_000)
    result: dict[str, Any] = {"document": frame.evaluate(DOCUMENT)}
    languages = result["document"]["languages"]
    for language in languages:
        frame.locator(f"[data-prototype-lang={language}]").click()
        page.wait_for_timeout(300)
        result[f"sections_{language}"] = frame.evaluate(DOCUMENT)["sections"]
        page.screenshot(path=str(out / f"{label}-document-{language}.png"))
    czech = "cs" in languages
    if czech:
        frame.locator("[data-prototype-lang=cs]").click()
        page.wait_for_timeout(300)
        chrome_cs = frame.evaluate(CHROME)
        result["chrome_czech"] = (
            chrome_cs["toggle"].startswith(CZECH_CHROME[0]) and chrome_cs["expand"] == CZECH_CHROME[1]
        )
        frame.locator(f"[data-prototype-lang={languages[0]}]").click()
        page.wait_for_timeout(300)
    frame.locator("#agnes-prototype-window").scroll_into_view_if_needed()
    page.wait_for_timeout(500)
    result["window"] = frame.evaluate(VIEWPORT)
    result["chrome_window"] = frame.evaluate(CHROME)
    window_layout = frame.evaluate(LAYOUT)
    page.screenshot(path=str(out / f"{label}-window.png"))
    frame.locator("[data-prototype-expand]").click()
    page.wait_for_timeout(900)
    expanded = frame.evaluate(VIEWPORT)
    result["chrome_expanded"] = frame.evaluate(CHROME)
    expanded_layout = frame.evaluate(LAYOUT)
    moved = [
        key
        for key, box in window_layout.items()
        if key not in expanded_layout
        or any(abs(a - b) > LAYOUT_SLACK_PX for a, b in zip(box, expanded_layout[key], strict=True))
    ]
    result["layout"] = {"compared": len(window_layout), "moved": len(moved), "examples": moved[:3]}
    result["window_matches_expanded"] = bool(window_layout) and not moved
    result["expand_button"] = frame.evaluate(EXPANDED) and expanded["width"] == expanded["inner"][0]
    page.screenshot(path=str(out / f"{label}-expanded.png"))
    page.keyboard.press("Escape")
    page.wait_for_timeout(500)
    result["escape_returns"] = not frame.evaluate(EXPANDED)
    result["focus_back_on_expand"] = frame.evaluate(FOCUSED_EXPAND)
    page.keyboard.press("Enter")
    page.wait_for_timeout(500)
    result["enter_expands"] = frame.evaluate(EXPANDED)
    frame.locator("[data-prototype-expand]").click()
    page.wait_for_timeout(500)
    result["back_button_returns"] = not frame.evaluate(EXPANDED)
    chrome_clear = all(
        state["bar_clear_of_app"] and state["marks_in_bar"] and not state["chrome_in_app"]
        for state in (result["chrome_window"], result["chrome_expanded"])
    )
    result["chrome_clear"] = chrome_clear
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
            result["window_matches_expanded"],
            chrome_clear,
            result.get("chrome_czech", True),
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


DONE_BUTTONS = """() => [...document.querySelectorAll('#agnes-spa button')]
  .filter((b) => b.textContent.trim() === 'Done' && b.getClientRects().length).length"""
TAB_COUNTS = "() => document.querySelector('#agnes-spa [role=tablist], #agnes-spa [role=radiogroup]')?.innerText || ''"
NOTE_LOOK = """() => {
  const note = document.querySelector('agnes-prototype-marks')?.shadowRoot?.querySelector('.latest')
  if (!note || !note.textContent) return null
  const style = getComputedStyle(note)
  return { image: style.backgroundImage.slice(0, 80), color: style.backgroundColor }
}"""
FILL = """() => {
  const stage = document.getElementById('agnes-prototype-stage')
  const frame = { top: 0, bottom: stage.clientHeight }
  const shown = (el) => el.getClientRects().length > 0
  const views = [...stage.querySelectorAll('.split-view')].filter(shown)
  const rows = [...stage.querySelectorAll('.resolve-row, [role=option]')].filter((row) => {
    const box = row.getBoundingClientRect()
    return box.height > 0 && box.top < frame.bottom && box.bottom > frame.top
  })
  return { views: views.length, gaps: views.map((v) => Math.round(frame.bottom - v.getBoundingClientRect().bottom)), rows: rows.length }
}"""
MISSING_SHOWN = "() => { const h = document.querySelector('agnes-prototype-missing'); return !!h && !h.hidden }"
FOCUS_INSIDE = """() => document.hasFocus() && !!document.activeElement &&
  document.getElementById('agnes-prototype-window').contains(document.activeElement)"""
NOT_RECORDED_CANDIDATES = ("/people", "/artifacts", "/library", "/home", "/chats", "/dashboard")
FILL_SLACK_PX = 16


def fill_check(frame: Any) -> dict[str, Any]:
    found: dict[str, Any] = frame.evaluate(FILL)
    found["passed"] = all(gap <= FILL_SLACK_PX for gap in found["gaps"]) if found["gaps"] else None
    return found


def simulated_success_check(page: Any, frame: Any, out: Path, label: str, go: Any) -> dict[str, Any]:
    go("/inbox")
    page.wait_for_timeout(1500)
    done = frame.locator("#agnes-spa button", has_text="Done").first
    if not done.count():
        return {"clicked": False, "passed": None, "why": "no Done button on this layout"}
    before = {"done": frame.evaluate(DONE_BUTTONS), "tabs": frame.evaluate(TAB_COUNTS)}
    done.click()
    page.wait_for_timeout(500)
    toasts = frame.evaluate(TOASTS)
    mark = frame.evaluate(LATEST_MARK)
    note = frame.evaluate(NOTE_LOOK)
    page.screenshot(path=str(out / f"{label}-inbox-done.png"))
    page.wait_for_timeout(3500)
    after = {"done": frame.evaluate(DONE_BUTTONS), "tabs": frame.evaluate(TAB_COUNTS)}
    page.screenshot(path=str(out / f"{label}-inbox-done-after.png"))
    toasts += frame.evaluate(TOASTS)
    no_success = not any(toast["type"] == "success" or "Undo" in toast["text"] for toast in toasts)
    return {
        "clicked": True,
        "toasts": toasts,
        "mark": mark,
        "note_background": note,
        "before": before,
        "after": after,
        "put_back": after == before,
        "passed": no_success and after == before,
    }


def missing_check(page: Any, frame: Any, out: Path, label: str, recorded: set[str]) -> dict[str, Any]:
    for path in NOT_RECORDED_CANDIDATES:
        if path in recorded:
            continue
        href = "[href=" + json.dumps(path) + "]:visible"
        link = frame.locator("#agnes-rail a" + href + ", #agnes-spa a" + href).first
        if not link.count():
            continue
        link.click()
        page.wait_for_timeout(2500)
        shown = frame.evaluate(MISSING_SHOWN)
        page.screenshot(path=str(out / f"{label}-not-recorded.png"))
        if shown:
            frame.locator("agnes-prototype-missing button.back").click()
            page.wait_for_timeout(1500)
        return {"path": path, "shown": shown, "back_hides": not frame.evaluate(MISSING_SHOWN), "passed": shown}
    return {"path": None, "passed": None, "why": "every candidate screen is recorded or has no link"}


def focus_check(page: Any, frame: Any) -> dict[str, Any]:
    expand(page, frame)
    for _ in range(40):
        page.keyboard.press("Tab")
    inside = frame.evaluate(FOCUS_INSIDE)
    for _ in range(3):
        if not frame.evaluate(EXPANDED):
            break
        page.keyboard.press("Escape")
        page.wait_for_timeout(500)
    returned = not frame.evaluate(EXPANDED)
    return {"focus_inside_after_40_tabs": inside, "escape_returns": returned, "passed": inside and returned}


def send_check(page: Any, frame: Any, out: Path, label: str, go: Any, paths: list[str]) -> dict[str, Any]:
    for path in paths:
        go(path)
        page.wait_for_timeout(3000)
        box = frame.locator("#agnes-spa textarea[data-prototype-composer]:visible").first
        if not box.count():
            row = frame.locator("#agnes-spa [role=option]:visible, #agnes-spa .list-row__main:visible").first
            if row.count():
                row.click()
                page.wait_for_timeout(3000)
            box = frame.locator("#agnes-spa textarea[data-prototype-composer]:visible").first
        if frame.evaluate(MISSING_SHOWN):
            page.screenshot(path=str(out / f"{label}-send-not-recorded.png"))
            return {"path": path, "passed": None, "why": "the conversation opened here is not recorded"}
        if not box.count() or box.evaluate("(b) => b.disabled || b.readOnly"):
            continue
        box.focus()
        page.keyboard.type("Prototype send check")
        page.keyboard.press("Enter")
        page.wait_for_timeout(3500)
        text = frame.evaluate("() => document.getElementById('agnes-spa').innerText")
        page.screenshot(path=str(out / f"{label}-send.png"))
        toasts = frame.evaluate(TOASTS)
        stuck = "Sending" in text[-600:]
        app_failure = "Failed to send" in text
        failed = any(words in text for words in NOT_SENT)
        return {
            "path": path,
            "stuck_sending": stuck,
            "marked_not_sent": failed,
            "app_failure_wording": app_failure,
            "mark": frame.evaluate(LATEST_MARK),
            "success_toast": any(toast["type"] == "success" for toast in toasts),
            "passed": failed and not stuck and not app_failure,
        }
    return {"path": None, "passed": None, "why": "no recorded screen with a message box"}


def locked_composers(frame: Any) -> list[str]:
    found: list[str] = frame.evaluate(LOCKED_COMPOSERS)
    return found


ANSWER_FIELD = "#agnes-spa form textarea:visible, #agnes-spa form input[type=text]:visible"


def answer_check(page: Any, frame: Any, out: Path, label: str, go: Any) -> dict[str, Any]:
    go("/inbox")
    page.wait_for_timeout(1500)
    answer = frame.locator("#agnes-spa button:visible", has_text="Answer").first
    if not answer.count():
        return {"passed": None, "why": "no Answer button on this layout"}
    answer.click()
    page.wait_for_timeout(800)
    field = frame.locator(ANSWER_FIELD).first
    if not field.count():
        return {"passed": None, "why": "Answer opened no form field"}
    field.fill("Prototype answer check")
    send = field.locator("xpath=ancestor::form[1]").locator("button[type=submit]:visible, button:not([type]):visible")
    if not send.count():
        return {"passed": None, "why": "the answer form has no submit button"}
    send.last.click()
    page.wait_for_timeout(1500)
    mark = frame.evaluate(LATEST_MARK)
    page.screenshot(path=str(out / f"{label}-inbox-answer.png"))
    return {"mark": mark, "passed": bool(mark)}

from __future__ import annotations

from playwright.sync_api import sync_playwright

BROWSERS = ("chromium", "firefox", "webkit")
EXPECTED = "ready"


def main() -> None:
    with sync_playwright() as playwright:
        for name in BROWSERS:
            browser = getattr(playwright, name).launch()
            page = browser.new_page()
            page.set_content(f"<p id=probe>{EXPECTED}</p>")
            text = page.inner_text("#probe")
            version = browser.version
            browser.close()
            if text != EXPECTED:
                raise SystemExit(f"{name}: rendered {text!r}")
            print(f"{name} {version}: ok")


if __name__ == "__main__":
    main()

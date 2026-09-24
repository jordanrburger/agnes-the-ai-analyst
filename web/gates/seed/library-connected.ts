import type { Page } from '@playwright/test'

/**
 * Put the reader on the connected side of the Library's "connect Agnes to your tools" invitation.
 *
 * `library.html` renders that banner only `{% if not library_connected %}`, and the flag behind it
 * (`app/web/router.py::_has_connected_tools`) is instance state, not page state: arriving at
 * `/how-it-works` sets `use_anywhere` on the reader's journey row, permanently, for every later
 * page. `/how-it-works` is itself in this manifest, so on a fresh instance whether a Library page
 * carries the banner is decided by which of the two the runner happened to schedule first — the
 * banner was present in CI's parallel run and absent in a serial local one, and the gate reported
 * that as a finding about `/data-packages`.
 *
 * Every entry `_render_library` serves needs the seed, not just the one that happened to report
 * it: `/library`, `/data-packages` and `/memory` are one template behind three named destinations
 * (`/marketplace` is the fourth and is skipped, being a redirect under this gate's switches), so
 * seeding a subset only moves which of them loses the race.
 *
 * Reaching the connect page first pins the state instead of racing it. It pins it to "connected",
 * because that is the direction a seed can reach: nothing resets a journey row, so the opposite
 * would last exactly until the first run. The banner's own WCAG contrast finding — white on the
 * paper theme's emerald `--ds-primary`, ~2.5:1 — is therefore out of this gate's sight; it is real,
 * it is pre-existing, and it is the same instance-wide token decision the allowlist already records
 * for `#0284c7`.
 */
export async function seed(page: Page): Promise<void> {
  await page.goto('/how-it-works', { waitUntil: 'load' })
}

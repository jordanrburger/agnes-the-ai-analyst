# external-links-say-so

**Status:** proposed

**Rule:** A link that opens another site or a new tab says so the same way everywhere: it carries the ↗ mark, tells a screen reader it opens a new tab, and never opens a new tab without it.

**Applies to:** every link in the React app that opens in a new tab: another site, a published artifact or app, a document, a provider's console, a reader-host page.

**Not for:** links that stay in the same tab (in-app paths and same-tab external sign-in hops), downloads (`download`), a row that opens a record in a new tab where the row says so itself (`ListRow` `newTab`, which keeps the screen-reader text without the mark), and Jinja pages.

**Why:** On 2026-11-05 about 70 links in routes and features opened a new tab, each its own way: 47 hand-set `target="_blank"` on `AppLink`, some with an `ExternalLink` icon in four sizes, some with a " ↗" in the text, most with nothing; another 45 used the design system's `Link`, which always opens a new tab and shows no mark. A person could not tell which links leave the page. TEAG-1451.

**Enforcement:**

- spa: structure. `AppLink` takes `external`, which sets `target="_blank"` and `rel="noopener noreferrer"`, adds the ↗ mark and the screen-reader text "(opens in a new tab)"; its type no longer accepts `target`, so a hand-set new tab does not compile. Guard: `web/src/patterns/ux-external-links.test.ts` fails, in routes and features, any element with `target="_blank"` and the design system's `Link`, unless the file is a `debt` entry in `web/ux-exemptions.json` whose `count` covers it; the total only goes down.
- jinja: review only.

**Known gaps:**

- 32 files with 48 findings are `debt`: 45 uses of the design system's `Link` (each becomes `<AppLink external>`, checked by eye because the design-system `Link` also styles the text) and three new tabs set through an object (`target: '_blank'`): the Artifacts title link, a marketplace quarantine action and the issue Markdown links.
- A new tab opened from script (`window.open`) is review only.
- An `aria-label` on an external `AppLink` gets " (opens in a new tab)" appended unless it already says "new tab".

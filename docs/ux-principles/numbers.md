# numbers

**Status:** accepted

**Rule:** A number, a file size, a percent or an amount of money is written in the viewer's locale by the one shared formatter for its kind: grouped digits ("12,345"), sizes in binary units with at most one decimal ("1.5 MB"), percents with the locale's percent sign, money in its own currency with that currency's symbol.

**Applies to:** every count, measure, size, share and cost shown in the React app: table cells, facts, KPI tiles, toasts, placeholders, limits in error messages.

**Not for:** numbers that are not read by a person — CSS custom properties, SVG coordinates, values sent to the server or stored. Dates and times, which follow [dates](dates.md). The noun beside a count, which follows [plurals](plurals.md). Jinja pages and server-rendered text.

**Why:** On 2026-11-03 `web/src` formatted numbers about 160 ways: `toFixed` and `toLocaleString('en-US')` in 62 files, and some 15 local `formatBytes`/`fmtSize`/`fmtN` helpers. They disagreed on KB vs KiB, on 1000 vs 1024, on "1.0 KB" vs "1 KB", and on whether a count gets grouping. One formatter per kind gives one format everywhere.

**Enforcement:**

- spa: `formatNumber(value, { digits?, fixed?, compact? })`, `formatBytes(bytes)`, `formatPercent(ratio, { digits?, fixed? })`, `formatMoney(amount, currency, { digits?, compact? })` for an amount in any ISO currency and `formatUsd(amount, digits?)` for dollars in `web/src/patterns/numberFormat.ts`, all on `Intl.NumberFormat` in the viewer's locale. ESLint `agnes/no-raw-number-format` (`web/eslint.config.js`) fails `.toFixed(`, `.toLocaleString(` and `new Intl.NumberFormat(` in `web/src/routes`, `features`, `chrome` and `api`. Guard: `web/src/patterns/ux-numbers.test.ts` runs the same detector against `web/ux-exemptions.json`; an exempted file is skipped by the lint rule, and the number of `debt` entries only goes down (it is 0).
- jinja: review only. When a Jinja page's number is touched, format it with the locale.

**Known gaps:**

- A number interpolated as is (`${count}`) is not caught; it shows without grouping.
- `web/src/patterns` is not scanned, because the helpers and the drawing code (sparklines, avatars, motion) live there.
- Home number tiles format an amount as money only for the currency codes `features/dashboard/tileView.ts` recognises; another ISO code shows as a plain number.
- Durations ("1.5 s", "3 h") are built from `formatNumber` plus a unit; there is no shared duration formatter yet.

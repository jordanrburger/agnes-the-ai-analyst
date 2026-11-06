# Marketplace feature parity: Jinja → React

Rows from the Jinja → React parity audit (keboola/agnes-the-ai-analyst#3132) for the Marketplace pages:
`/marketplace/flea/{id}`, `/marketplace/curated/{marketplace}/{plugin}` and their inner skill and agent pages
(`app/web/templates/marketplace_item_detail.html`, `marketplace_plugin_detail.html`, `_quarantine_banner.html`,
`macros/_trustmark.html`, deleted in 7bb0d03b6f), and the `/marketplace` index (rendered by `features/library`).
`[x]` = covered by the React head; "(decided: …)" marks a deliberate difference; "(confirmed by …)" names who
accepted it.

## Detail header

- [x] Trust level beside the title: **Organization** (building mark, "Published by your organization") for a
      curated or organization-published item, **Verified** for a verified community item, **Community** otherwise —
      `_trustmark.html` `level_for`, `mark(form='label')` (React: `AuthorTrust level="org"`, also on the Library row's `Provenance` so both say the same; ported, U5, TEAG-1186)

## Quarantine note

- [x] Owner and admin see the verdict with its findings listed in the open (manifest issues, security findings,
      content issues, reviewer findings, override reason) — `_quarantine_banner.html` `<ul>` (React: `quarantineNote`
      lists them in the `Note` body, not under Details; ported, U29, TEAG-1186)

## `/marketplace` index

- [x] "Connect your AI tools" banner (decided: shown on the Library only, `LibraryPage.tsx`; confirmed by
      Evgeniia, 2026-11-02, U22)

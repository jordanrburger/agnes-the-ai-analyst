### Changed

- Home: number tiles are redesigned. The whole tile opens its artifact, the value is the hero with a compact change chip beside it, a sparkline shows only when the number has a history, and the source and freshness sit on one muted line. The ⋯ menu is gone: on hover or focus a small cluster offers Why? (only when the number moved) and remove (with Undo); on touch the remove icon stays visible. A number that fails to load shows a short "Couldn't load" with Retry, and the Add a number tile matches the new cards.
- In the new look, headline numbers on Admin overview, Adoption (and a person's adoption), Telemetry, Session analysis, Activity center, a data app's Usage and the workspace status use the same card as Home numbers: value hero, change chip, a trend line when there is a series, the footnote as one muted footer line; selected filter cards stay marked. Charts in a card (a data app's Opens per day) sit on the same surface. Today's look is unchanged.
- Home: "Add numbers to Home" is a wide gallery of cards that look the way they will on Home (value, change chip, trend line, source and freshness), grouped by artifact. Clicking a card pins or unpins it, a pinned card has the accent ring and ✓ On Home, the dialog stays open so you can pick several while Home updates behind it, and Done closes it. Asking Agnes to track a new number is the first row, right under search.
- In the new look, Admin overview's Needs you cards are links as a whole card, without the underline under the number.

### Fixed

- Home: a connected calendar or Linear now shows the tool's logo, says it's connected and that Home doesn't list meetings or issues yet, and offers to ask about them in chat plus a link to the connection.

### Internal

- Shared patterns `MetricCard` (with `MetricCardGrid`), `DeltaChip` and `Sparkline`, each with a story and a README entry; `MetricTile` builds on them.

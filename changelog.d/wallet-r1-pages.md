### Changed

- **Every Agent Wallet section and purchase has its own page.** `/wallet/reconciliation`, `/wallet/mandates` and `/wallet/purchases/<purchase id>` open directly from a link or a bookmark; a purchase that does not exist answers 404.
- **One place to resume reconciliation.** When reconciliation is halted, the banner links to the resume form in `/wallet/settings`, which asks for an optional reason, instead of resuming from the banner itself.
- **A control's result shows the Remaining Exposure before and after.** Freezing or unfreezing the wallet, freezing a Spending Allowance, revoking a Spending Mandate, blocking or unblocking a merchant and resuming reconciliation now show what could still be spent before the action next to what remains after it.
- **Wallet tables stay usable on a normal screen.** The row actions on Merchants and Allowances stay pinned to the right while a wide table scrolls, a long merchant address wraps inside a readable column, and the current section in the wallet's section bar and a deleted person or agent are readable at WCAG AA contrast.

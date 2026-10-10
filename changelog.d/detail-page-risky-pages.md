### Changed
- **Wallet detail pages describe the thing you opened.** A person, purchase,
  spending mandate or merchant page now has its own header — its type, a line
  about it and its status badge — instead of repeating the wallet list's header.
  The wallet-wide "Freeze wallet" no longer appears on these pages. Freezing an
  allowance, revoking a mandate and blocking a merchant moved from the side
  column into the header's ⋯ menu as red items, with the same confirm-with-reason
  dialogs; "Set merchant limits" is a header button. On a purchase, the three
  incident shortcuts name what they act on ("Revoke this purchase's mandate",
  "Block merchant Acme", "Freeze Dana's allowance"). A frozen allowance's ⋯ menu
  links to Spending Allowances, where it can be unfrozen, and a deleted person
  shows a Deleted badge.
- **A person's admin page keeps destructive actions behind ⋯.** Reset password
  stays visible; Deactivate and Delete person sit in the ⋯ menu, Delete last and
  in red. For a deactivated person, Reactivate is the visible button. On your own
  account neither Deactivate nor Delete is offered.
- **Store submission pages lead with the verdict.** The header shows a readable
  verdict ("Blocked by review", "Published by override") with one sentence on
  why and a link to the findings, then a single primary action. Rescan, Download
  bundle, "Manage this item" and Delete sit in the ⋯ menu, Delete last. The
  metadata moved into a Details card, the review banner sits under the title,
  "Retry LLM" is now "Retry review" to match the banner, and the back link reads
  "All submissions".
- The ⋯ menu on server-rendered detail pages works and looks the same in every
  theme, closes on Escape (returning focus to ⋯), on a click elsewhere or when
  focus leaves it, and opens toward the screen's middle on phones.

### Fixed
- Opening an MCP source that does not exist shows a not-found page with a link
  back, instead of a page of placeholders with live buttons and an error toast.
- A session transcript that does not exist says so and hides "Download .jsonl",
  instead of showing an error line under a working download button.
- The side column on React detail pages lists its facts as open groups instead
  of bordered cards.

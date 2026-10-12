### Changed
- **Detail pages share one header contract.** Every detail page names what it is in
  the line above the title, shows at most one status badge beside the title, and
  lays out its actions as one secondary action, one primary action, then the ⋯
  menu. Destructive menu items sit last, after a separator, in red. Titles on
  detail pages are 28px (22px on phones), the hairline under the header is gone,
  and on phones the actions follow the description instead of preceding it.
- **Long code blocks stop at about 24 lines** with a "Show all N lines" toggle,
  instead of scrolling inside a short box.

### Internal
- `PageHeader` gains `status`, `secondaryAction`, `primaryAction`, `menu` and
  `menuLabel`; `OverflowMenu` items gain `danger` and `disabled`; `DetailPage`
  requires `eyebrow` and `DetailSection` takes `tone: 'danger'`. A guard test
  (`detail-header-guard.test.ts`) keeps detail pages off free-form header
  `actions` and `badges`; six pages are allowlisted until their own fixes land.
  A *Rules* story under *Archetypes / DetailPage* documents the anatomy, rules
  and visual grammar next to the pattern's other states.

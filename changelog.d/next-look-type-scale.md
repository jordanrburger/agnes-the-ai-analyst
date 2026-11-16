### Changed
- **Text in the new look follows one type scale in light and dark.** Body text is
  14px in both themes (light paper was 16px), small print is 12px, and page and
  list titles use the 600 weight. Raw pixel sizes in shared CSS now go through the
  scale tokens, so 14.5px and 12.5px one-offs snap to the scale.
- **Each text size has one line height in the new look:** 16px for 11–12px text,
  18px for 13px, 20px for 14px, 24px for 16 and 18px, as `--ds-lh-*` tokens (with
  `--ds-lhr-*` ratios for inherited text). The classic look keeps its sizes and
  line heights.
- **Rail controls sit on the control-height scale in the new look:** collapse and
  Help 28px, search 36px, the account row 36px with 8px corners; admin row icon
  buttons use 8px corners.
- **The agent panel on the Agents page is quieter.** Cards have smaller titles
  with a muted summary when collapsed, About reads as text and turns into a field
  on click (pencil on hover), the docked panel drops its duplicate header and
  divider, and it docks from 1280px wide instead of 1024px.
- **Chat messages fade under the header when scrolled** instead of being cut off.

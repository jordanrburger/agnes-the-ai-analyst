### Changed
- The chat composer has two rows: the message gets the full width, and one toolbar sits underneath with + on the left and the approvals and model pickers, call and Send on the right. The pickers drop their chevrons, and approvals shows as a hand icon with the level in its tooltip. While Agnes is answering, the model picker and call step aside; approvals stay.
- "Chat without memory" moved from its own button into the + menu as a checkbox item. A "Memory off" chip still shows in the toolbar while it's on.
- A follow-up queued for the designer shows as a pending message above the composer instead of a line under it.
- Stop is a solid dark circle with a small square, the same size as Send and the same as the Home composer's Stop. It no longer shows a blue-violet gradient with a pause icon.
- Focusing or typing in any composer (chat, Home, Ask dock, Agnes dock) shows a calm accent edge instead of the animated rainbow glow. The glow now appears only while Agnes is working.

### Fixed
- A paused or read-only chat composer now looks unavailable (grey fill) instead of identical to an active one.
- On narrow screens, Stop and Send no longer slide to the left of the composer's tool row.
- The model picker's menu no longer has doubled padding (a wide left inset and an empty band at the bottom); it matches the approvals menu.

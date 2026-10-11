### Changed
- **The Artifacts page is the new design for everyone.** `/artifacts` now serves the page that was previewed as design B: tabs for All I can see, My work, Sent to me, Watching and Trash (and All on instance for admins), saved views, a Filter menu, Display with Grid or List, details beside the list, bulk actions, New artifact, What can artifacts do? and My watches. The old addresses `/artifacts-preview` and `/artifacts-filters` redirect to `/artifacts` with their query. The artifact page's "Shared with me" links now read "Sent to me", the tab they open.

### Removed
- **The previous Artifacts list and the design A preview.** The server-rendered list page, its scripts, the design A page and the `artifacts_list_preview` switch are gone, along with the preview banner, "Back to the current page" and the preview's feedback button. The generic `/api/ui-previews` endpoints stay with no preview registered.

### Changed

- The report list on `/me/issues` and `/admin/issues` reads ID, Title, Category, Status, Updated, Created, with the admin queue's Reporter after Title. "Age" is gone: it showed the time of the last activity under a name that reads as time since filing, so it is now two columns that say which is which. Hovering either time shows the absolute date. Replies is gone too.
- A support reply is tinted a light yellow, from a new `--ds-support-*` token pair with its own dark-theme values. It sits on the same side of the thread as this instance's own admin, and only the badge told the two apart.

### Fixed

- A reply from the support tracker, or a status change it made, only showed up after a page reload. An open report now checks for new comments every 10 seconds and the list refreshes every 30, both only while the tab is visible and again straight away when it becomes visible. A refresh adds the comments it has not seen in `created_at` order, so a late-delivered reply lands where a reload would put it, and retries a new reply's images for a couple of minutes, since the tracker's files are fetched after its push is answered. It never touches the reply box or pending attachments, and repaints the admin panels only when the status or tracker link they act on actually moved.

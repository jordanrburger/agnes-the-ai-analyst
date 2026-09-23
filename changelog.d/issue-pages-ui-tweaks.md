### Changed

- The report list on `/me/issues` and `/admin/issues` reads ID, Title, Category, Status, Updated, Created, with the admin queue's Reporter after Title. "Age" is gone: it showed the time of the last activity under a name that reads as time since filing, so it is now two columns that say which is which. Hovering either time shows the absolute date. Replies is gone too.
- A support reply is tinted a light yellow, from a new `--ds-support-*` token pair with its own dark-theme values. It sits on the same side of the thread as this instance's own admin, and only the badge told the two apart.

### Fixed

- A reply from the support tracker, or a status change it made, only showed up after a page reload. An open report now refreshes every 10 seconds and the list every 30, while the tab is visible and again when it becomes visible, without touching the reply box, pending attachments or a note being typed. An attached image that is not fetched yet is retried for about two minutes before it reads "not available".

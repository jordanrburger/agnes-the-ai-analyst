### Fixed

- A SharePoint change notification no longer freezes the web app while its database work waits: the webhook's connection lookup, credential lookup and signing, extraction dispatch, audit write and cursor update now run in a worker thread instead of on the request event loop.

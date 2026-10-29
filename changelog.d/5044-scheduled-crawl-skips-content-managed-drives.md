### Fixed
- With `sharepoint.read_model: document`, the scheduled SharePoint crawl (`extraction.schedule`) no longer crawls a connection whose drives the content delta already follows. The sweep reports it under `skipped_connections` with reason `content_managed`. A connection with a drive the delta does not manage yet is crawled as before, and so is every connection in the `collection` model.

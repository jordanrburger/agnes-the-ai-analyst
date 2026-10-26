### Added

- The new Data sources page's SharePoint source details now carry the source's settings: the credential (certificate thumbprint with copy, subject and expiry, or client secret) with Update to paste or upload a new certificate or secret, the crawl schedule (instance cadence, off, or a custom cadence) and the default crawl filter date, the claim extraction policy (retry, transport, provider, Vertex region), a read-only view of the effective configuration and its scopes, a redaction preview, and a shard preview (also linked from Run now). Editing a folder's since-date to an earlier one in Edit sharing offers to list those folders again so older documents are picked up.

### Internal

- The data-sources overview's SharePoint cell carries the connection's credential details (origin, thumbprint, subject, expiry).

### Added

- The new Data sources page closes the last gaps against the classic page:
  - Every card names its connection: the Keboola stack and bound project, the BigQuery project, or the SharePoint tenant with its scopes and site. The default connection is marked "default".
  - The list header counts the sources and explains where Google Workspace is. The vault-key notice gives the key-generation command again.
  - SharePoint sources:
    - **Claims rejected in the last pass:** rejected quotes, deferred, protocol errors and rejected citation links, each with the documents and the reason.
    - **What a running crawl is doing:** the current and recent documents, throttling, paused OCR, and per-shard progress with stuck shards.
    - **Per-crawl document lists:** failed, skipped and given-up documents.
    - **Crawl detail:** unchanged and renamed documents, documents older than the since-date, bytes downloaded, and cost per stage.
    - **Claim extraction status:** the ETA and whether it is continuing.
    - **Folders:** a read-only list with their collection, access state, since-date and anonymization.
  - The list refreshes while a SharePoint crawl runs.
  - The storage token says whether it comes from the vault or an environment variable.
  - BigQuery enforcement lists what Passthrough needs.

### Internal

- The data-sources overview carries each stored connection's identity line and a SharePoint source's last claim extraction pass rejections.

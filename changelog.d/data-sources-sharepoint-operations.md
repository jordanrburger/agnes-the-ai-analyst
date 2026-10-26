### Added

- The new Data sources page's SharePoint source details now run and watch crawls: Run now with its options (list every folder again, retry failed or empty documents, re-process everything, re-balance the shards, documents in parallel, time limit), Stop and Cancel for a crawl that has run too long, a live status line, Indexed / Not indexed / Last run / Spent / Next run, the not-indexed reasons with their retries, claim extraction and its progress with the knowledge graph's node and edge counts, the last ten crawls with per-document error detail, and the completeness view. Test connection checks the certificate and every reachable site, including Sites.Selected grants, and the menu links to the fleet view.

### Internal

- The data-sources overview's SharePoint cell says whether crawling and claim extraction are ready on this instance, and when the next scheduled crawl is due.

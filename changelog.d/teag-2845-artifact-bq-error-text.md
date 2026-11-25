### Fixed
- **A failed live-data query now reads as one plain sentence.** Readers of an
  artifact saw the query layer's raw error, cut at 500 characters, including
  Google's own BigQuery message. Each error now says what is missing, where,
  and who to ask; the full error stays in the server log. A person who reads
  BigQuery as themselves and lacks `roles/serviceusage.serviceUsageConsumer`
  on the billing project is now told so, instead of getting the service
  account's wording.

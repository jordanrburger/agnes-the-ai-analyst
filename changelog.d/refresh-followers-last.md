### Changed
- **Live reports with repeated CRM reads open faster.** A refresh now starts the entries that fetch new data before the entries that only replay a paged fetch another entry is already walking, so no refresh worker sits idle waiting.

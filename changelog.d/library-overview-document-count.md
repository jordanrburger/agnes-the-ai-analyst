### Fixed

- **The classic Library overview counts every document it can read.** The "has access to N documents" line counted rows on the Files tab, so a folder such as a SharePoint mirror counted as one document however many files it held. It now adds up the readable files inside each folder plus the loose files, with thousands separators (TEAG-615).

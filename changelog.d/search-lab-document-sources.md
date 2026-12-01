### Added
- Document source pilots can connect Google Drive, Confluence Cloud and Domino to Collections, with each reader's access verified against their source account.
- Confluence connection settings let administrators manage approved attachment download hostnames.
- Pilot Collections can return cited lists, totals and joins from complete sets of authorized tables.
- Exact document calculations can select named subjects and require evidence for every requested value.
- Pilot administrators can approve exact calculations on reviewed records from original text and Markdown documents with source line citations.
- Pilot administrators can publish approved table and column names so chat can prepare an exact calculation from a plain-language question.
- Approved Calculations let chat find and prepare a private list, total or join with a defined Collection scope and units.
- Readers can check and correct selected names before running a private document calculation.
- An approved sum of rates can display its total in percentage points.
- Large GPU OCR imports can plan batches from staged PDFs and collect prepared pages from several batches at once.
- Supported connected XLSX workbooks retain exact cell values and cite the original sheet and cells.
- Supported UTF-8 CSV files and plain HTML tables can supply exact source rows. Complete calculations require verified source coverage for every visible document.
- Searches scoped to pilot document Collections include readable ontology aliases when embedding the question.

### Changed
- The offline Docling batch planner checks byte limits for both original PDFs and extracted raster pages.
- Ongoing CPU OCR requires text from every selected page when a document needs multiple requests.
- Docling OCR rejects documents whose assembled text exceeds the document character limit.
- SharePoint can use a document preparation profile for an individual scope where the optional Docling runtime is installed.
- When enabled, SharePoint documents can be indexed in a separate pilot Collection with access verified against each reader's linked Microsoft Entra account.
- The SharePoint reader pilot can select confirmed folders from an existing connection while the ordinary crawler is disabled.
- Interrupted Google Drive and Confluence imports can reuse verified preparations on the next refresh.
- Reader-scoped document search preserves source folders. SharePoint consolidation refuses Collections reserved for reader-scoped imports.
- Chat validates a document calculation before offering its private result. Opening the result checks the reader's current access.
- Access administration excludes reader-specific files from previews and searches for grantable resources.
- Private document results show the original fields of a combined record identifier.
- Chat can find approved calculations for the operation requested in the question.
- Chat can continue through approved calculations when its response budget fits only part of a discovery page.

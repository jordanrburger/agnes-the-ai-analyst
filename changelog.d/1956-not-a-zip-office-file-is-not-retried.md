### Fixed

- A `.docx`, `.xlsx` or `.pptx` that is not a zip package (a legacy or password-protected Office file saved under the new extension, a truncated download in SharePoint itself, an empty file) is now counted as a deterministic rejection. After the usual number of attempts with an unchanged `cTag` it is skipped without being downloaded again, instead of being fetched and converted on every failed-file replay. The error message now says what the file is (`an OLE2 compound file`, `a zip with no readable end`, `a PDF`, `empty`, `an unrecognised format`).

### Fixed
- **A chat attachment that the Library cannot store now says so.** A `.doc` or `.svg` dropped into chat was kept for the conversation but silently not saved to your Library; the upload response's `delivery_warning` now names the type and what to do (save as `.docx`, export a PNG). A test now fails when chat accepts a file type that the Library neither stores nor declares as refused.
- **The Library accepts `.htm`, `.markdown`, `.log` and `.text` uploads.** Each already had a text reader; only the upload allow-list refused them.
- The collections upload docs no longer list `tiff`, which is refused because the vision API cannot read it.

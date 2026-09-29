### Fixed

- **Uploading a skill, agent, or plugin whose bundle contained an unusual `{{var|...}}`-shaped fragment could stall the request.** The non-blocking "add parameterization" recommendation counted `{{...}}` placeholders with a regex that goes quadratic on a long, never-closed run of whitespace after a `{{name|` prefix (no per-file size cap on this check, unlike the static-security scan's 256 KiB limit), and Python's `re` holds the GIL for the whole match. The counter is now linear, and every file the old pattern counted (or didn't) is counted the same way.

### Added
- **The Library can take macro-enabled Excel workbooks (`.xlsm`) and Visio diagrams (`.vsdx`).** Behind the
  `library_xlsm_and_visio` rollout switch (off by default; turn it on in `/admin/server-config`). An `.xlsm`
  loads as one queryable table per sheet, like an `.xlsx`, and its macros never run. A `.vsdx` is indexed as
  text, one section per page listing every shape's text and the connections between labelled shapes, by a
  dependency-free reader that works on every image. Off, both are refused at upload as before. See
  `docs/feature-flags.md` and the Library section of the user documentation.

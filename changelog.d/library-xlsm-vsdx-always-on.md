### Added
- **The Library takes macro-enabled Excel workbooks (`.xlsm`) and Visio diagrams (`.vsdx`).** An `.xlsm`
  loads as one queryable table per sheet, like an `.xlsx`, and its macros never run. A `.vsdx` is indexed as
  text, one section per page listing every shape's text and the connections between labelled shapes, by a
  dependency-free reader that works on every image. Both are on for every instance; there is no setting.

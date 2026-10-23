### Added

- Artifacts: the backend of the Markdown web editor, behind the new `artifact_web_editor` switch (off by default). A person keeps private working copies of a document (new, or taken from the Markdown source of an artifact they can edit) that are saved with a revision check, previewed on the reader host through a single-use code and published as a version; a retry of a publish returns the version it already made instead of publishing twice. A Markdown document whose front matter says `agnes: {mode: slides}` renders each part between top-level `---` rules as one slide.

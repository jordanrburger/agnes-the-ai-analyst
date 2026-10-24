### Fixed

- **Artifact covers come only from the author.** A cover is now an image an Editor uploaded or the `og:image` the document itself declares; Agnes no longer picks the first large embedded picture. A newly published deck no longer shows a speaker photo or a picture from a late slide on its card; without an author image, the generated title card is shown. A version published earlier keeps its cover until a new version is published or a cover is uploaded. Fixes #5469.

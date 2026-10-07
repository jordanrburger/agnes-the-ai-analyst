### Internal
- New `ProseView` frontend pattern for pages whose body is one Markdown document (permalinked headings, optional "On this page" outline, `[!NOTE]` callouts, numbered steps, sibling nav and footer), rendered through the design system's escaping `Markdown`. Its pilot, `/documentation/{slug}`, ships built but still served by the Jinja page (`spa: false`), with a registered `doc_page` entity so the shell answers an unknown slug with the same 404 once it flips (#3131).
- New `IndexCardLink` frontend pattern: the body of an index card that opens a record, drawn as card text rather than as a link. The documentation index and AI Studio cards use it.

### Fixed
- Links on the new React pages use the instance's primary color instead of the browser's default blue, including links inside rendered Markdown, which the dark theme showed in white. Each card on the documentation index now opens its page wherever it is clicked, not only on the title.

### Fixed

- **Upload to Store no longer draws a box inside a box.** The type and *Publish as* choices and the file drop areas sit flat in their section: the chosen option is tinted, the others show a hover tint, and a drop area is a grey well instead of a dashed frame. The same holds for these controls in any card of a React page.

### Internal

- Frontend gates are green again on `main`: the `/store/new` structure comparison masks the legacy wizard as well as the React builder, and the store-submission and session-transcript seeds run in the `instance-state` setup, so no page's two renders straddle another page's seed.

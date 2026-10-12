### Internal
- The web app's `ProseView` pattern can render stored HTML that the server already sanitized (news), through a new `html` body and a `ProseHtml` block, styled by the shared news content vocabulary. It is the one place in the patterns allowed to set inner HTML. No page uses it yet; the staged `/news` and `/whats-new` heads will.

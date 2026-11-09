# settings-overview-outcomes

**Status:** proposed

**Rule:** A settings overview describes saved outcomes in collapsed summaries and exposes actionable problems without opening their settings.

**Applies to:** management pages with collapsed settings sections and contextual summaries.

**Not for:** activity history, personal preferences, or a pending form value that has not been saved.

**Why:** An artifact owner needs to identify the current version, audience and content-validity problem before opening a form. Equal-weight empty sections and counts alone hide the next meaningful action. The approved artifact page proposal applies this outcome; broader adoption remains a proposal.

**Enforcement:**

- spa: review only. Artifact management uses saved section summaries and promotes validity problems above the collapsed settings. Existing SectionCard structure keeps the section summary visible while its body is folded.
- jinja: review only. Touched management pages must distinguish saved summaries from pending form values and surface actionable problems outside collapsed forms.

**Known gaps:**

- Other management pages have not been audited for meaningful collapsed summaries.
- A summary must not invent facts or expose information the caller cannot read; those contracts still require role-aware implementation review.

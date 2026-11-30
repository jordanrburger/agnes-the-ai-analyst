# settings-overview-outcomes

**Status:** accepted

**Rule:** A settings section that starts collapsed says in its summary what is saved in it, the value or state, never what the section is for; a problem a person can fix is visible without opening any section.

**Applies to:** every settings section that starts collapsed on a management or settings page, whether or not it has a summary yet, and the settings front page.

**Not for:** activity, history and usage sections, personal preferences, related-record lists, and a pending form value that has not been saved.

**Why:** An owner needs to see the current audience, data identity or failing check before opening a form; equal-weight sections that only describe their purpose hide the next meaningful action. Reworded to be testable after an audit of every settings page (TEAG-3129).

**Enforcement:**

- spa: review only. Artifact management (`features/artifact-detail/useSettingsSections.tsx`) shows saved values in section summaries and promotes reach and validity problems above the collapsed settings; `SectionCard` keeps the summary visible while its body is folded.
- jinja: review only. Touched management pages distinguish saved summaries from pending form values and surface actionable problems outside collapsed forms.

**Known gaps:**

- The data app page (`features/data-app-detail/sections.tsx`) shows a fixed description instead of the saved value in Agents, Signals, Runtime settings, Variables & secrets, Jobs, App-owned tables and Files; access and data identity are visible in the "Who sees what" panel.
- A summary must not invent facts or expose information the caller cannot read; that stays a role-aware review.
- No guard yet: a collapsed section whose summary is missing or a fixed string could be caught structurally.

### Internal
- The React `FormPage` pattern gains a single-file upload field (accepted
  types, size cap, current file), a length limit with a live counter and a
  format pattern on text fields, `visibleWhen` to show a field only for some
  values of another, and help or read-only values computed from the current
  form values. No page uses them yet; existing FormPage pages are unchanged.

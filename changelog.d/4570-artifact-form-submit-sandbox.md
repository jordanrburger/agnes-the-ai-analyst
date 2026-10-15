### Fixed
- **A form in an artifact can send answers from its submit button.** With form
  responses on, pressing a `<form>`'s submit button (or Enter in one of its
  fields) did nothing, because the reader sandbox refuses form submission
  before the form's `submit` handler runs, so `Agnes.respond` never opened the
  confirmation window. The helper now turns that click or Enter into a
  synthetic `submit` event on the form, after the form's own validation; the
  sandbox stays closed and nothing is ever submitted to a server (#4570).

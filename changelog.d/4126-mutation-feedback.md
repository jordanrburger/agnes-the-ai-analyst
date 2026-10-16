### Changed
- A failed action in the web app that had no error message of its own now shows one: an error toast with the server's reason and a hint to try again or reload, instead of a button that quietly returns to its idle state.

### Internal
- New UX principle `mutation-feedback` (proposed): every action reports its outcome. The SPA's query client shows a default error toast for any mutation without its own `onError`; mutations that show their error in place opt out with `meta: { errorShownInline: true }`.

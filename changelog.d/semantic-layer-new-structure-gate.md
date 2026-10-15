### Internal
- The frontend structure gate masks the app footer on `/semantic-layer/new` by
  the selector the React shell renders (`.site-footer`); the previous
  `.idx > footer` matched only the Jinja twin, so `main`'s gates failed with
  "record extra in React: AgnesPrivacy".

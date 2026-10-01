### Internal

- React pages are now held to the design system: ESLint refuses a native `<select>`, `<input>`, `<button>`, `<table>` or `<textarea>` and any `.css` import in `web/src/routes/` and `web/src/features/`, and a ratchet test refuses a new `stylesheets` entry in `web/spa-routes.json`. The pages that predate the rule are frozen in `web/design-system-baseline.json`, which only shrinks, and the migration recipe in `docs/frontend-spa.md` no longer extracts a template's CSS for the React page.

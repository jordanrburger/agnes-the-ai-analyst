# field-errors-at-the-field

**Status:** accepted

**Rule:** An error about one field, from the browser's checks or from the server, shows next to that field; a message for the whole form is only for an error that belongs to no field.

**Applies to:** every form in the React app that sends what a person typed: `FormPage` sections, dialogs (`DialogShell`), side panels and step forms.

**Not for:** a form with one field (its message already sits at the field), search boxes and filters, chat composers, and Jinja pages.

**Why:** The server refuses input field by field (557 `Field(...)` constraints and 92 validators in `app/api` on 2026-11-05, plus coded refusals such as `slug_exists`), and `FormPage` puts those errors at their fields. No hand-built form did: they showed every refusal as one message at the bottom of the dialog, so a person had to work out which of four fields "String should have at most 120 characters" meant. TEAG-1455.

**Enforcement:**

- spa: `FormPage` maps the server's field errors onto its fields. A hand-built form maps them with `placeErrors(error, { field: [codes] })` from `web/src/api/errorMessages.ts`: `at(field)` is the field's message (a validation error naming the field, or a refusal whose code belongs to it), shown as `FormGroup.Error` in that field's `FormGroup` with `state="error"`; `rest` is the form-level message, empty when everything was placed. Guard: `web/src/patterns/ux-field-errors.test.ts` fails, in routes and features, a file that renders two or more text fields, sends a request (`useMutation`, `.mutate(`, `mutateAsync(`) and uses none of `placeErrors`, `FormPage` or `useFormSections`, unless the file is a `debt` entry in `web/ux-exemptions.json`; the total only goes down.
- jinja: review only.

**Known gaps:**

- No file is `debt`: the last seven forms moved to `placeErrors` (TEAG-3055), and the ceiling is 0.
- The guard is a heuristic per file: a form whose fields and request live in different files is not seen, and a file passes once it uses `placeErrors` for one of its forms. Review covers the rest.
- Focus does not move to the first field in error on submit, in `FormPage` or in hand-built forms; that is a later step.
- A server refusal with a free-text detail and no code or field cannot be placed, so it stays a form-level message until its endpoint returns a code.

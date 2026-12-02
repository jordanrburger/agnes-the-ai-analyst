# loading-and-error-states

**Status:** accepted

**Rule:** While data loads, a page or a part of it shows the shared skeleton in its place; when it fails to load, it says so in words with a Try again that loads it again — never a blank area, a raw error string or a spinner of its own.

**Applies to:** every page, section, panel, dialog body and list in the React app that loads its data from the server: the first load of a page (the archetype's skeleton) and every part that loads after it (a section's own query, a side panel, a dialog that fetches).

**Not for:** a button's own busy label while its action runs ("Saving…", which follows [mutation-feedback](mutation-feedback.md)), a failure of an action the person triggered (a save, a delete; mutation-feedback again), streaming chat output, and Jinja pages.

**Why:** On 2026-11-04 nine route and feature files drew `Skeleton` or `DotsLoader` themselves, 172 failed states in 148 files offered no way to load again, `DetailPage` rendered nothing at all when a page failed without a `failed` node, and pages wrote load errors as raw `error.message` text in several shapes. Decision D19 already made loading a skeleton; this principle covers the failed half and ties both to one rule. TEAG-1304.

**Enforcement:**

- spa: structure. `IndexPage`, `IndexSection` and `DetailPage` draw the skeleton while `query.isPending` (D19), and when the query they are given has `refetch` (a TanStack `useQuery` result does) their failed state gets a Try again that calls it; `DetailPage` with no `failed` node now shows a failed `StateView` instead of a blank page. `StateView state="loading"` is the skeleton for a part that loads later. `LoadFailed` (`what`, `query`) is the failed state for a part: 404 shows not found, 403 a no-access state, both without Try again; anything else says "Couldn't load <what>." with the readable reason from `humanError` and a Try again that refetches only that query. Its `query` must carry `refetch`, so a hand-built query object without one fails the type check. Guard: `web/src/patterns/ux-loading-and-error-states.test.ts` fails, in routes and features, a `Skeleton`, `DotsLoader`, `Spinner` or `Loader` of the page's own, and a `StateView state="failed"` with no `action`, unless the file is a `debt` entry in `web/ux-exemptions.json` whose `count` covers them; the total count only goes down.
- jinja: review only.

**Known gaps:**

- A page that passes an archetype (not `LoadFailed`) a hand-built query object without `refetch` gets no Try again; the guard does not see it.
- A page that passes `DetailPage` its own `failed` node keeps that node as it is; when it is a `StateView` with no action the guard counts it, so the fix is to give it a Try again.
- Whether a failed message written by hand (an `IndexBody`/`IndexSection` `messages.failed` string) is readable is review only; `LoadFailed` and the archetype defaults build theirs from `humanError`.
- A part that renders nothing while it loads or after it fails (no `StateView` at all) is review only. The debt pass (TEAG-3059) fixed the ones in the files it touched, including `FormPage` and `ProseView`, which rendered nothing on a failure without a `failed` node.

# Promote flow — draft to prod

Run this exact sequence once the user picks "Publish" at the preview
`AskUserQuestion` (SKILL.md section 3). Never run any step of it before that
explicit choice.

1. **Close the preview pane first** — `agnes_data_app_close(<draft_slug>)`.
   Do this before anything else so the pane never ends up pointing at an
   app that's mid-teardown or already deleted.
2. **Bring `main` into the draft branch and push**, in the app's managed
   repo, so the draft is not behind live:

   ```bash
   git checkout <draft_branch>
   git merge main
   git push
   ```

   Resolve any conflicts in the draft, never on `main`.
3. **Publish** — `data_app_publish_draft(<prod_slug>, <draft_slug>)`. It moves
   live to the draft's head (fast-forward only), deploys the prod app and
   removes the draft with its container and branch. `draft_behind` means
   `main` moved again: repeat step 2. `draft_moved` means the draft changed
   under you: re-read it and call again. A failed deploy keeps the draft;
   read the error, fix it and call again.
4. **Ask who should see it** — SKILL.md §3b: `data_app_share_get(<prod_slug>)`,
   then `data_app_share(...)` once the user answers. Never skip this step
   silently and never decide it yourself.
5. **Data identity, only if asked** — if the user wants each viewer to see
   only their own data rather than the owner's, `data_app_set_data_identity(
   <prod_slug>, "viewer")`. This redeploys the app and requires a
   Postgres-backed Agnes instance (`501 requires_postgres_backend`
   otherwise) — tell the user plainly if it's unavailable rather than
   retrying.

Do not reorder steps 1 and 3: closing the preview before touching anything
else avoids a window where the user-visible pane points at a draft that is
mid-removal. Steps 4 and 5 come after, once prod is stable.

After promote, update the managed repo's root `CLAUDE.md` `# App context
(maintained by Agnes)` section (SKILL.md section 6) with anything a future
conversation should know before editing this app again — new data sources
wired in, key decisions made this session, anything fragile to be careful
with on the next iteration.

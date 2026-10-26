### Removed
- **The `/_legacy` copies of Home, Library, Chats, Activity, Semantic layer,
  Store upload, Data apps, Agents and First-time setup are gone.** Those pages
  already run in React; only the `/_legacy/...` URLs of their old Jinja
  versions stop answering. The old non-API `POST /slack/bind` form handler is
  removed too; binding goes through `/api/slack/bind` as the page already did.

---
title: Review artifacts for clean-up
summary: List the artifacts you can open with what helps decide what to keep, and move many of them to the trash at once.
section: Building with {{ brand }}
order: 34
requires: better_search
---

After an import, or when a library has grown for years, many artifacts are
old copies, drafts nobody opens or pages whose owner has left. **Content
review** lists every artifact you can open with the facts that help you
decide what to keep, and lets you move the ones you no longer need to the
trash in one step. Nothing is deleted for good: an artifact in the trash can
be restored.

## See what could be cleaned up

In a terminal:

```
agnes artifact review --origin confluence --older-than 365 --max-inbound 0
```

An agent asks the same with the `artifact_review` tool, for example when you
say "which imported pages has nobody touched for a year?". Each artifact in
the list shows:

- when it last changed, and in which age group: under 90 days, 90 to 365
  days, 1 to 3 years, over 3 years, or unknown. For an imported artifact this
  is the date from the source system until someone publishes a new version in
  {{ brand }}. For an artifact made in {{ brand }}, publishing any of its
  pages counts as a change too;
- where it came from (`person`, `agent`, `confluence`, `notion`);
- its owner, and whether that person's account is still active;
- the Spaces it is in, among those you can open;
- how many other artifacts link to it. Only links in the main document of
  those artifacts are counted, not links on their pages, so 0 means "no link
  found", not "nobody links here";
- how many related links it has;
- how often it was opened in the last 180 days, where you may see that (as on
  the artifact's own readership numbers);
- how many other artifacts have the same title;
- whether you may move it to the trash.

Above the list is a summary of everything that matches, not only the page
you see: how many artifacts in total, per origin, per age group, with an
inactive owner, with no links to them, with a namesake, and per Space. The
terminal list prints the totals; `agnes artifact review --json` and the
`artifact_review` tool carry the split per origin, age group and Space. In the
JSON and the tool, titles and owner names are wrapped in untrusted-content
markers so an agent treats them as data; the terminal list prints a warning
instead.

The list holds the artifacts you own and those shared with you, the same ones
your artifacts list shows. It is not every artifact on the instance, also for
an admin. Links, related links and namesakes are counted among those
artifacts, whatever you filter by.

You can narrow the list:

- `--origin confluence` keeps one origin.
- `--space SPACE_ID` keeps the members of one Space you can open.
- `--owner-inactive` keeps artifacts whose owner's account is deactivated;
  `--owner-active` the others.
- `--older-than 365` keeps artifacts last changed more than 365 days ago.
  Artifacts of unknown age are left out.
- `--max-inbound 0` keeps artifacts no other artifact links to.
- `agnes artifact review budget` keeps artifacts with "budget" in the title.
  Only the title is searched.
- `--sort` orders by `oldest` (the default), `newest`, `inbound` (fewest
  links first), `opens` (fewest opens first; those whose opens you may not
  see come last) or `title`.
- `--limit` sets how many rows a page shows; when more follow, the last line
  gives the `--cursor` value for the next page; `--json` prints the full
  answer for a script.

## Move artifacts to the trash

Check first what would happen:

```
agnes artifact review-trash ID1 ID2 ID3 --dry-run
```

For each artifact you see whether it can be moved and, if so, which
artifacts you can open link to it, so you know which links will stop
working. If the links could not be checked, the line says so; other
artifacts may then still link to it. A dry run moves nothing; the audit log records only that a check was made,
with how many artifacts it covered. Then run the same command without `--dry-run`; it asks you to
confirm, or pass `--yes`. An agent uses the `artifact_review_trash` tool; where
your agent asks before it changes anything, you approve the move first.

You can move up to 100 artifacts at a time. Each one is checked on its own,
right before it moves, and the answer says for each:

- **trashed**: it is in the trash now;
- **would_trash**: a dry run says it can be moved;
- **already_trashed**: it was already in the trash;
- **forbidden**: you can open it but are not an Editor, also when your
  Editor role was taken away while the command ran;
- **not_found**: it does not exist or you cannot open it;
- **error**: it could not be moved this time; the others still move. Try
  again.

Running the same command again is safe. If an answer got lost, the artifacts
that already moved show as already in the trash to their owner and admins,
and as not found to an Editor, because only the owner and admins see an
artifact in the trash.

Restore an artifact with `agnes artifact restore ID`.

Content review is there only where Nearby artifacts is turned on.

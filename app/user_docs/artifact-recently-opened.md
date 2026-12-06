---
title: Finding artifacts you opened recently
summary: See the artifacts you opened in the browser, newest first, remove one or clear the list, and choose how long it is kept.
section: Building with {{ brand }}
order: 37
requires: artifact_recently_opened
---

Every artifact you open in the browser, as a reader page or on its details page
in [Artifacts](/artifacts), goes into your own Recently opened list. So does one you
open with a connection in the Agnes app for iPhone (older versions of the app did not count). Only you see
it: the artifact's owner, its editors and the admins of this instance never do.
Opening an artifact from the command line or through an agent does not add it.

## Seeing the list

In [Artifacts](/artifacts), open the **Recent** tab. It lists what you
opened, newest first, each with when you last opened it; select a row to open
the artifact again. Each row starts with the same preview as its card. Under
the title you see the owner ("You" for your own), **Final** when it is final,
and **Updated since you opened** when someone else published a change after
your last visit. Your own edits and changes to your own artifacts do not count. **Find in history** finds rows by title or owner, ignoring
case and accents, across your whole history. Filters and saved views do not
apply to this tab.

From a terminal, signed in with `agnes auth login`:

```bash
agnes artifact recent
agnes artifact recent --limit 20 --json
```

The newest open comes first. Opens within about a minute of each other count
once. An artifact you can still open shows its current title, its owner and a
link. One you can no longer open, because it was unshared, moved to Trash or
its public link changed, keeps the title it had when you opened it and has no
link; on the web tab it shows as a single line, "No longer available to you",
and cannot be opened from the list. Being in the list never gives you access: opening an artifact always checks
your access again.

Your own agent, which runs Artifact updates, can read the list when you ask it about
something you looked at earlier. It sees only the artifacts it can reach itself,
and it does not copy the list into its digests.

The Agnes app for iPhone reads the list with your sign-in, to keep what you opened on the phone
where saved copies are on ([Agnes for iPhone](/documentation/iphone-app)). A copy opened
without a connection is not added to the list, and removing an entry does not remove a copy from the phone.

## Removing entries

On the Recent tab, the × at the end of a row removes that entry, and
**Clear history…** in **History settings** removes everything after you confirm
it.

From a terminal:

```bash
agnes artifact recent remove <artifact id>
agnes artifact recent clear
```

Removing one entry takes it off the list until you open that artifact again.
Clearing removes everything at once and cannot be undone; an open that was
already on its way when you cleared is not added back.

## How long it is kept

This instance keeps the list for a number of days its admins set (90 by default).
You can choose a shorter time for your own list. On the Recent tab, open
**History settings**, pick 7, 30 or 90 days (up to the instance's limit) and
select **Save**; picking the instance's limit goes back to its default. From a terminal:

```bash
agnes artifact recent retention
agnes artifact recent retention --days 14
agnes artifact recent retention --reset
```

A shorter time deletes older entries straight away, and they do not come back if
you later choose a longer time. `--reset` follows the instance's limit again. If
an admin lowers the instance limit below your choice, the lower limit applies
until it is raised.

Removing, clearing and the retention setting need more than the sign-in of `agnes auth login`:
use the Recent tab, or a personal access token with the full surface.

The same actions are available to assistants as the `artifact_recent`,
`artifact_recent_remove`, `artifact_recent_clear` and `artifact_recent_settings`
tools.

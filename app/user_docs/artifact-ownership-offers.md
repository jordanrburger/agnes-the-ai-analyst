---
title: Handing an artifact to someone else
summary: Offer an artifact you own to another person; it changes hands only when they accept, and you stay an Editor.
section: Building with {{ brand }}
order: 35
requires: artifacts
---

## What an offer is

When you no longer want to own an artifact, offer it to the person who should. Nothing changes until
they accept. Until then you stay the owner and can cancel the offer. You do not need an Admin.

You can offer an artifact you own, to one active person on this instance, one offer at a time. An
Admin who wants to hand over somebody else's artifact uses the Admin transfer instead.

## Offering an artifact

In the web app, open the artifact's **People & access** section (or **Sharing**) and choose **Offer ownership…**, pick the person, add a note if you like and choose **Send offer**. While the offer waits, the same place says you are waiting for the person to accept and offers **Cancel offer**. From a terminal, or an MCP client signed in with your personal token (`artifact_transfer_offer`):

```
agnes artifact transfer offer <artifact> --to colleague@example.com --message "You run this report now"
```

The note is optional and at most 1000 characters.

The person you offer it to is told in their Inbox, by email and in chat. They see the artifact's
title, your name, your note and the date, even if they cannot open the artifact today. They do not see
its content, its summary, who it is shared with or its live-data account, so do not write anything in
the title or the note that they should not read.

Only you can do this, signed in as yourself: the web chat assistant and OAuth connectors cannot offer,
accept, decline or cancel an offer. Use the artifact page, the `agnes` command line, or an MCP client
signed in with your personal token.

A workflow cannot be offered this way: a workflow's handover also moves its approvals, triggers and
tasks, so an Admin does it.

## Answering an offer

If you are offered an artifact, open the offer from your Inbox (it works even if you cannot open the artifact yet) or from the banner on the artifact page (when you can already open it), and choose **Accept** or **Decline**. The offer email names these places too, in case a mail filter removes its link. Or use:

```
agnes artifact transfer list
agnes artifact transfer accept <offer-id>
agnes artifact transfer decline <offer-id>
```

You accept the artifact as it is at the moment you accept, not as it was when the offer was made: its
title, content and sharing can change while the offer waits. The offer has no expiry.

If the artifact shows live data under a service account and that account does not cover everyone the
artifact would reach with you as owner, you cannot accept yet. The offer stays open, and the owner is
told to change who the live data reaches first.

## What happens when you accept

- You become the owner.
- The previous owner becomes an Editor, with their own access to the artifact, and is told.
- Your own sharing entry for the artifact is dropped, because ownership replaces it.
- Everyone else keeps the access they had. Live-data sessions opened before the change stop working and
  start again on the next load.
- Versions keep their authors and their review state; no new version is made.
- Agent permissions the previous owner gave to edit the content end. You can grant your own.

## What does not move

The artifact's pinned chat agent, report actions and the agents they use, other people's watches and
webhooks, membership of Spaces that hold other artifacts, refresh jobs already queued (they stay
attributed to whoever asked), and the access of the agent that published it, which ends with the
previous owner.

## When an offer closes by itself

An offer is closed, for good, when the artifact is moved to the bin (restoring it does not bring the
offer back), when either person is deactivated (reactivating does not bring it back), when ownership
changes another way, or when the artifact becomes a workflow. Make a new offer if you still want it.

Limits: one open offer per artifact, 50 offers a day per owner, and a person receives at most 20 email
and chat messages a day about ownership.

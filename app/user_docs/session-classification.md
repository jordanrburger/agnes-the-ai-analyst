---
title: How your sessions are classified
summary: What a session's rating checks, what each category means, and how to see or report a rating.
section: Help and privacy
order: 11
---

If your administrator turns on sensitivity checks, {{ brand }} rates each of
your Claude Code and Codex sessions, and each of your conversations in
{{ brand }} (web chat, Slack or Teams messages, API conversations and agent
runs). The rating decides who else may read the conversation. This page says
what is checked and what you can do about a rating. Who reads what is on
[Privacy and your data](/documentation/privacy-and-your-data).

## The categories

Each rating answers Yes or No, with a score, for each category:

- `mnpi`: confidential company information.
- `personal`: content unrelated to work.
- `pii_high`: high-risk personal data.
- `secrets`: a key or token, such as an API key or a password token.

Your instance may add categories of its own.

## What happens after a rating

Your administrator sets an action for each category:

- `record` stores the answer and changes nothing else.
- `restrict` makes the conversation readable only by a super admin, and by you
  unless your administrator chooses otherwise.
- `erase` restricts it and erases its content from the server after a hold
  period, 7 days by default.
- `off` does not use the category.

A Yes on a category with no action restricts. Shipped actions: `personal` and
`pii_high` erase, `mnpi` restricts, `secrets` records.

## Secrets

Before a conversation is sent for rating, {{ brand }} looks for known kinds of
keys and tokens and records whether it found one as `secrets`. Every key it
finds (API keys, JSON web tokens, GitHub tokens, Slack tokens, AWS access keys
and private key blocks) is replaced with a placeholder before rating, so the
rating service never receives it.

- **`record` is the shipped action for `secrets`.** It only stores the Yes or
  No. The conversation stays as readable as before.
- **`restrict` limits who can read it.** After a Yes, only a super admin (and
  you, unless your administrator chose otherwise) can read the conversation.
  Some administrators choose `restrict` for secrets.
- **Neither action removes the key.** The key stays in your conversation as you
  wrote it, and a stored copy of the conversation still holds it. The
  placeholder only protects the copy sent to the rating service.
- **Not every key is found.** The check knows a fixed list of key shapes. A
  password, or a key of another shape, is not detected.

If you pasted a key into a conversation, rotate the key: replace it with a new
one and revoke the old one. Nothing is erased for you.

## Where you see a rating

The Ratings view of [your activity](/me/activity?view=ratings) lists each of
your rated sessions and chats with each category's score and its Yes or No.
`agnes sessions ratings` lists the same in the terminal, and
`agnes sessions ratings --history` lists the earlier ratings of your own
sessions, newest first. You never see another person's ratings, nor the
ratings a session had before it became yours.

## Report a wrong rating

Press **Report a wrong rating** on the row in the Ratings view, or run
`agnes sessions report <id> -m "what is wrong"` (`chat/<id>` for a chat). The
report is an issue, listed in [your issues](/me/issues), that administrators
with transcript access read. It carries the decision, not the scores.

## For super admins

A super admin changes a decision with **Change decision** on the Sensitivity
view of the Session analysis page, whose Ratings list searches by thread id.
`agnes sessions ratings --all` lists every session's current rating, and
`agnes sessions ratings --history --all` lists the earlier ratings, newest
first (`--csv` for a spreadsheet), each with the owner when rated; that is
empty for ratings archived before this version. Each read is audited.

## Tips

- You can restrict one of your own sessions at once with **Restrict** in the
  Sessions table of [your activity](/me/activity?view=sessions), without
  waiting for an answer to a report.
- A session you mark private is never rated.

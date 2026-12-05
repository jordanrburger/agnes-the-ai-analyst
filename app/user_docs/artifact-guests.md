---
title: Guests on an artifact
summary: Invite a person outside your organization to read or comment on one artifact, and what a guest can and cannot do.
section: Building with {{ brand }}
order: 37
requires: artifact_guests
---

A **guest** is a person outside {{ brand }} who was invited by email to read
or comment on **one** artifact. A guest never gets a {{ brand }} account and
sees nothing else: not your other artifacts, not the Space the artifact is in,
not {{ brand }} itself.

An Editor of the artifact invites guests. Your admins decide whether guests
are allowed at all, and can end every guest session at once.

## Invite a guest

You need to be an Editor of the artifact. Open the artifact, then **Share**
(or the **Sharing** / **People & access** section of its settings). Under **Guests**:

1. Enter the guest's **email** and the **name** others will see next to their
   comments.
2. Choose a **role**, Reader or Commenter.
3. Choose how long **access lasts**: 7 days, 30 days, 90 days or a year.
4. Select **Invite guest**.

Before you invite, read the note above the form: guests see the comments this
artifact's comment visibility allows, including earlier and resolved
threads, and every time they open the artifact the read is recorded under
their name.

The guest gets an email saying who invited them, which artifact, until when
they have access, and that their reads are recorded. The email links to the
artifact's guest sign-in page; it contains no code. Inviting the same address
again renews the invitation and signs out any open session.

You cannot invite guests, and the form is not shown, when:

- your admins have turned guests off, or do not let people outside the
  organization in at all;
- {{ brand }} cannot send email, or has no address for shared artifacts;
- the artifact has live data, or is in the bin.

Without email you can still change the role of guests you already invited,
extend their access or remove them.

One person can send at most 50 invitations a day, one artifact can receive at
most 200 a day, and one address at most 5 a day for the same artifact.

## Manage guests

The **Guests** list shows each guest's role, whether their access is live,
expired or removed, until when it lasts, when they last signed in and who
invited them. For each guest you can:

- **change the role** — they are signed out and sign in again;
- **extend** their access by 30 days;
- **remove** them — you are asked first; their access ends at once and their
  comments stay.

While an artifact has a guest who can still sign in, every comment and reply
box tells members what guests can read.

From the command line: `agnes artifact guests list|invite|role|extend|remove
<artifact>`.

## Guest roles

A guest has one of two roles on the artifact they were invited to. A guest's
role is the only thing that counts for them: the artifact's other sharing
settings never add to it.

| Role | Can |
|---|---|
| **Reader** | Read the artifact and the comments they are allowed to see. Never comments, replies or sends a form answer, even while commenting is open to everyone who can open the artifact |
| **Commenter** | Read, comment, reply, send form answers, and withdraw or delete their own comments |

Guests see comments the way the artifact's comment visibility says: when
comments are visible to everyone who can open it, a guest sees the whole
discussion, including earlier and resolved comments; otherwise a guest sees
only their own. Comments by a guest show their name followed by "(guest)".

## Signing in as a guest

A guest opens the artifact's link and chooses to sign in as a guest. They
enter the email address they were invited with and get a six-digit code and a
sign-in link by email. The code and the link work once, for 15 minutes. If
the address was not invited, the page answers the same way and no email is
sent.

A guest session lasts at most 12 hours, and never past the end date of the
invitation. The guest signs in again after that. **Sign out**, on the document
and on its comments page, ends the guest session at once. If
the same browser is also signed in to {{ brand }}, the {{ brand }} account is
used and the guest sign-in is ignored.

## Answers typed into a form are kept

When the artifact has a form a guest Commenter can answer, what they type is
kept in their browser, on this device only, for the version and page they are
reading. If they reload the page or come back to it on the same device, the
answers are back in the form, and the bar above the document says **Answers
kept on this device**. Nobody else sees them: not the artifact's Editors, not
your admins. When the browser cannot keep them, for example because the text
is too long, the bar says **Answers not kept on this device** and why.

Leaving the page asks first while some answers were not sent. Sending works
as before: the form opens a confirmation window and nothing is saved until
the guest presses **Save** there. The page then checks that the answers were
really saved: until it knows, the bar says **Answers not confirmed as sent
yet**, and once every kept answer was saved it says **Answers sent**. An
answer changed after it was sent counts as not sent again. A guest who sends
from one device or tab and comes back on another sees the same, because the
check is made on {{ brand }}. Pressing **Save** twice, or a retry after a
lost connection, saves the answer once. When the version the guest is
answering is no longer available, the confirmation window says so and saves
nothing; the answers stay kept on the page. The same happens when the guest
is no longer signed in there: the window asks them to sign in again and
sends nothing. A form with so many or such long fields that the answer does
not fit the confirmation window is refused before any window opens. **Sign out** removes the kept
answers from the device, also in the guest's other open tabs, and asks first
when some of them were not sent yet.

The answers are also kept for the guest's account on {{ brand }}, so they
come back when the guest opens the artifact on another device or browser and
signs in there. Once they are kept for the account, the bar says **Answers
kept on this device and for your account**. When the same answer was changed
on two devices, the latest edit wins, also when a device that was offline
reconnects later. When the guest's session runs out, the answers
stay on the device and are kept for the account again once the guest signs in.
Kept answers are removed when the guest is no longer invited, and after 30
days without a change (your admin can set another number of days).

Answers belong to the version they were typed on. When a guest has unsent
answers on another version of the artifact, the bar says **You have unsent
answers on Version 9**, with **Open Version 9** to go back and finish them
and **Discard unsent answers** to remove them. When all of a guest's unsent answers are
on one older version, opening the artifact's link brings them back to that
version, and the bar says that a newer version exists.

## When a newer version is published

While a guest reads the latest version of the artifact's main page, the page
says "A newer version is available · Switch" when someone publishes a new
one. The page never changes on its own: the guest keeps reading the version
they have open, and **Switch** opens the newest version. The notice is not
shown on the artifact's other pages or while reading an older version.

If the guest's access ends while the page is open (they are removed or signed
out, the session or the invitation ends, or guests are turned off), the
notice disappears and **Switch** goes away with it. The page notices within
about 30 seconds, and at once when the session ends.

## What a guest cannot do

- Mention people, or search for people to mention.
- Attach images to comments.
- Use chat, Discuss or Ask features.
- Open artifacts with live data: guests can only be invited to artifacts
  without live data.
- See the Space map or any other artifact.

## Reads are recorded

Every time a guest opens the artifact, the read is recorded under their
name. Editors see guest reads in the artifact's readers list, with the
guest's name marked "(guest)" and their email address. The guest's page says
that reads are recorded.

## When a guest's access ends

Removing a guest, changing their role, or the invitation reaching its end date
ends their sessions at once. A comment the guest was sending at that moment
is refused. Their earlier comments stay, still labelled with their name.

---
title: "Admin guide: setting up Google Chat notifications"
summary: What to create in Google Cloud and the Google Admin console so {{ brand }} can send people direct messages in Google Chat, and how to test it.
section: For admins
order: 31
audience: admin
requires: google_chat_notifications
---

With Google Chat notifications on, {{ brand }} sends people direct messages in
Google Chat as a Chat app of your organization, next to Slack and Telegram:
the notices those already carry (an artifact shared with someone, an access
request and its answer, an expiry reminder) and the important messages of a
person's Artifact updates. A notice goes to the first of Telegram, Slack and
Google Chat that reaches the person.

The messages go one way. {{ brand }} does not read what people write back to
the app.

Every {{ brand }} instance uses its own Chat app and service account, created
in your own Google Cloud project and Google Workspace. Nothing is shared with
other instances.

## What Google requires

- A Google Workspace organization, and someone who is a super admin in its
  Admin console.
- A Google Cloud project in that organization, and someone who can create
  service accounts and configure APIs in it.
- {{ brand }} must reach `chat.googleapis.com`, `admin.googleapis.com` and
  `oauth2.googleapis.com` over HTTPS. Nothing needs to reach {{ brand }}.

## 1. Set up the Google Cloud project

In the Google Cloud console, in the project you chose:

1. Enable the **Google Chat API**, the **Admin SDK API** and the
   **Google Workspace Marketplace SDK**.
2. Under **IAM & Admin > Service accounts**, create a service account (for
   example `agnes-chat`). It needs no project roles. Open it, choose
   **Keys > Add key > Create new key > JSON**, and keep the downloaded file
   safe: you give it to {{ brand }} in step 5.
3. Under **APIs & Services > OAuth consent screen**, set the user type to
   **Internal**.
4. Create a Pub/Sub topic (for example `agnes-chat-events`) and grant the
   principal `chat-api-push@system.gserviceaccount.com` the **Pub/Sub
   Publisher** role on it. Google Chat requires a connection for the app;
   {{ brand }} never reads this topic, so it needs no subscription.

## 2. Configure the Chat app

Open **Google Chat API > Configuration** and fill in:

- **App name**: {{ brand }}. **Avatar URL**: an image of your choice.
  **Description**: "Notifications from {{ brand }}. Replies are not read."
- **Interactive features**: on, with **Join spaces and group conversations**
  selected.
- **Connection settings**: **Cloud Pub/Sub**, with the topic from step 1.
- **Visibility**: make the app available to everyone in your organization.

## 3. Publish the app in your organization

Open **Google Workspace Marketplace SDK > App configuration**:

1. Set the visibility to **Private**, and select **Google Chat app** as the
   integration.
2. Fill in the **Store listing** (name, descriptions, icons, the required
   links) and **Publish** it. A private app is listed only in your
   organization.

## 4. Install the app and give the service account its role

In the Google Admin console (`admin.google.com`):

1. Open **Apps > Google Workspace Marketplace apps**, find the app and
   **install it for the entire organization**. This creates a direct
   message between the app and every person; it can take a few minutes.
2. Open **Account > Admin roles**, create a custom role with the privilege
   **Admin API privileges > Users > Read**, and assign it to the service
   account by its email address. {{ brand }} uses this role to look up each
   person's Workspace user by their email address; it does not use
   domain-wide delegation.

## 5. Turn it on in {{ brand }}

1. In [Instance settings](/admin/server-config/integrations), turn on
   **Google Chat notifications**. A **Google Chat** card appears under
   **Connections** on the same page.
2. Store the key: open the card, paste the whole JSON key file into
   **Service account key** and choose **Save key**, or run
   `agnes admin google-chat set-key --file key.json`. The key is kept only in
   the vault and never shown again. {{ brand }} accepts only a service account
   key file.
3. Send yourself a test message: **Send a test message** on the card (it also
   runs right after you save a key), or `agnes admin google-chat test`. It
   arrives in your Google Chat direct message with the app. When it does not,
   the answer names the reason and what to fix.

The card shows whether a key is stored and which service account it belongs
to, and **Remove key…** removes it; `agnes admin google-chat status` and
`agnes admin google-chat unset-key` do the same from the command line.
Storing or removing the key needs a super admin where the instance restricts
secrets to super admins. Changes apply without a restart.

## How {{ brand }} finds a person in Google Chat

{{ brand }} looks the person up in your Workspace directory by the email
address of their {{ brand }} account, checks that the Workspace user carries
that address and is not suspended or archived, and then asks Google Chat for
the app's direct message with them. It remembers the match. When the person's
{{ brand }} email address changes, or you store a different key, it looks them
up again.

When the Workspace user behind an email address changes, {{ brand }} keeps
the old match and stops sending to that person rather than switch to the new
user silently. Once you have checked that the change is expected, run
`agnes admin google-chat forget-binding person@example.com`; the next message
looks the person up again. For your own account,
`agnes admin google-chat test --rebind` does the same and sends a test message.

People who do not want these messages turn them off for themselves; their
other notifications are unchanged.

## When a message does not arrive

| The test says | What to do |
|---|---|
| `dm_not_found` | Install the app for the entire organization (step 4) and try again in a few minutes. |
| `directory_forbidden` | Assign the service account the custom role with Users > Read (step 4). |
| `chat_forbidden` | Check the Chat app configuration (step 2) and that the app is installed. |
| `key_invalid` | Store a new key from the service account (step 1). |
| `not_in_directory` | Your {{ brand }} email address is not a user of your Workspace. |
| `identity_mismatch` | The Workspace user for the email address changed (before a message goes out, {{ brand }} checks the Workspace user again when the last check is more than an hour old). Run the test with `--rebind` for yourself, or `forget-binding` for someone else. |
| `unavailable` | {{ brand }} cannot reach Google; check outbound HTTPS to the three addresses above. |

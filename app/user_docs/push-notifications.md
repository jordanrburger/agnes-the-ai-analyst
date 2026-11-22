---
title: Push notifications on your iPhone
summary: Get a push notification on your iPhone when an answer is ready or an approval or question is waiting for you, and manage the phones that receive them.
section: Using Agnes in your tools
order: 30
requires: push_notifications
---

## What it is

When you start a chat and leave, {{ brand }} can tell your iPhone the moment something needs you:

- **Answered** - your agent finished an answer.
- **Needs your approval** - the agent wants to run something that waits for your yes or no.
- **Needs your answer** - the agent asked you a question and is waiting.

The push notification shows the agent's name and one of those three lines. It never shows what you asked or what the agent wrote; open the chat to read it. It is not kept in your [Inbox](/inbox).

## When you get one

- Only for chats you started or are driving, never for a chat you are only watching.
- Not while you have that chat open on a screen that can answer it. If you close the window before an approval or question is answered, the push notification follows a few seconds later.
- Several answers in the same chat within 30 seconds become one push notification.
- A push notification for an approval or question is dropped when that question times out.
- Each approval or question gets its own push notification. Once it is answered anywhere, times out or is cancelled, {{ brand }} asks your phone to remove its push notification. This is best effort: a phone that is offline, or an app version that does not support it, keeps the notification, and answering from it is then refused because the request is already closed.

## On your iPhone

Install the {{ brand }} iPhone app from TestFlight, sign in to this instance
and allow notifications when the app asks. See
[The {{ brand }} app for iPhone](/documentation/iphone-app). The app asks once,
after your first sign-in; if you said no, turn notifications on for the app in
the iPhone's Settings.

- Tapping a push notification opens that chat, or the topic inside it.
- While you have that chat open in the app, no banner is shown for it.
- A push notification that does not belong to your current sign-in on the
  phone is ignored, so signing out or signing in as someone else never opens a
  chat of the previous account.
- If the chat is gone or closed by the time you tap, the app tells you so.
- If the instance has not set up push, the app works as before and shows no
  notifications.

## Your phones

A phone is registered by the {{ brand }} iPhone app when you sign in. Each phone is tied to the sign-in that registered it: if you revoke that sign-in's personal access token, or an admin does, the phone stops receiving push notifications at once. You can have a limited number of phones registered at the same time.

List the phones that receive push notifications, or remove one:

```bash
agnes push-devices list
agnes push-devices remove <id>
```

## For admins

Push notifications go through Apple's push service. They need an iPhone app build signed with the bundle ID you configure, plus an Apple push signing key for development builds, App Store builds or both. Without them this feature is off, and the iPhone app receives no push notifications.

1. In the Apple Developer account, create a push key and note the team ID and the key ID.
2. Open [Server config](/admin/server-config) and set the push settings: the team ID, the bundle ID and the key ID of each environment.
3. Store each key in the server's vault, from your own terminal. TestFlight and App Store builds use the production key, builds installed from Xcode the sandbox key:

```bash
agnes admin push-secret set sandbox
agnes admin push-secret set production
agnes admin push-secret status
```

The command reads the key from a hidden prompt, or from standard input with `--value-stdin`. The key is never shown again.

4. Turn on the push notifications switch in the same settings.

The settings and keys are read on every push notification and every phone registration, so a change applies at once. A phone that signs in while push is off, or while the key of its environment is missing, is simply not registered; it registers the next time the app is started after you finish the setup.

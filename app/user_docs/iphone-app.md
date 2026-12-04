---
title: The {{ brand }} app for iPhone
summary: Talk to your agents from your iPhone, see what needs you, get notified, read artifacts and open apps - sign in to this server, open a conversation or a topic, answer approvals and stop an answer.
section: Using {{ brand }} in your tools
order: 26
requires: agent_conversations
---

The {{ brand }} app for iPhone is a small, native way to talk to your agents
when you are away from your computer. It does a few things well:

- opens on **Home**: what needs you, the numbers you watch and today's meetings
  and issues, each with a short brief on request;
- lists what needs you - questions from agents, approvals and other work
  waiting on you - and opens each item where you handle it;
- starts a new conversation with {{ brand }} from the round {{ brand }} button;
- notifies you when an agent answers or needs your approval or answer;
- shows the agents you can talk to, with a dot on those that have something
  new for you;
- opens an agent's main conversation, lets you switch to one of its topics or
  start a new topic;
- sends your message and shows the answer as it is written, with the agent's
  tool steps folded under **Steps**;
- shows approval and question cards in the conversation, so you can answer
  them with a tap;
- stops an answer that is still running;
- lists the artifacts you can open, shows them in the app and lets you read
  and write comments on them;
- saves an artifact on the phone, so you can read it without a connection, if an
  admin of this server allows it;
- lists the apps you can open and opens them in Safari.

The tab bar has three tabs: **Home**, **Team** (your agents and their
conversations) and **Artifacts**. **Apps** and **More** open from the
**Apps and more** menu on **Home**.

On the open iPhone Duo, and on a large iPhone held sideways, **Home**, **Needs
you**, **Team** and **Artifacts** show their list beside what you chose. An artifact
opens beside the **Home** or **Needs you** list; an approval or a question waiting in a chat
opens its conversation in **Team**. Opening or closing the iPhone Duo keeps what you were
doing: the conversation, the message you were typing, an answer being written
and the artifact you were reading. A message you typed but did not send also
waits for you when you go to another conversation and back, until you close the
app, switch servers or sign out.

Everything else - your Library, editing or sharing artifacts, managing apps,
team channels, the rest of your Inbox and settings - stays on the web. It
needs iOS 17 or later.

## Installing the app

The app is distributed through TestFlight. Ask the person who runs this
server for an invitation or a public TestFlight link, open it on your
iPhone, install Apple's TestFlight app if you do not have it, and install
{{ brand }} from there. New builds arrive through TestFlight the same way.

## Signing in

1. Open the app and type the address of this server, for example
   `{{ server_url }}`. The address must start with `https`; the app adds it
   when you leave it out.
2. Press **Sign in**. A browser sheet opens on this server. Sign in there if
   you are asked to, and approve the request **Authorize the {{ brand }} iPhone
   app**. Only approve it if you just pressed **Sign in** in the app.
3. The sheet closes and the app opens on **Home**.

Approving creates a personal access token named *Agnes iPhone*, valid for 90
days, and keeps it in the iPhone's keychain, on this device only. When it
expires, or when the server no longer accepts it, the app returns to the
sign-in screen and asks you to sign in again.

## Several servers

The app can stay signed in to more than one {{ brand }} server at once, for
example your company's server and a test server. Open the account menu
(your profile icon) on the Home, Needs you, Team, Artifacts or Apps list: under
**Servers** it lists every server you are signed in to, with the number of new
items waiting on you there, for example *agnes.example.com (3)*. Choose one to switch to it;
the app then shows that server only, from its **Home**. **Add
server** asks for the address of another server and signs you in the same
way as the first time; signing in again to a server you already use
replaces that sign-in.

Notifications arrive from every server you are signed in to. Each one shows
under its title the address of the server it came from, after what it is about;
with a single server the address is left out. Tapping one switches to its server and opens what it is about. The number on the app
icon adds up the new items of all your servers; the number on the **Home**
tab counts only the server on screen. The icon stays current while
the app is closed: each notification brings its server's latest number, and
the icon adds it to the others. A notification that never reaches the phone
cannot update it, so the app also refreshes every server's number each time
you open it. A link to an artifact opens in the app for the server it
belongs to, switching to it if needed; a link the app cannot place opens in
Safari.

### Links tapped in other apps

If your server is set up for it, a link to an artifact (an address with `/p/`)
that you tap in another app, for example in Mail or a chat, opens the artifact
here, on its Page, version, section or comment. A link with campaign tags
(`utm_…`), and a link you open by typing it in the browser, stays in the browser.

- If a sheet is open in the app, or switching servers would drop a message you
  have not sent, the app asks first: **Open**, **Open in Browser** or **Not now**.
- If you are not signed in to the server of the link, choose **Open in Browser**
  or **Sign in**. After you sign in the artifact opens, within 10 minutes; if you cancel, it does not.
- If you do not have access, the link opens in the browser. Without a connection
  the app says so and offers **Try again**.
- When the app has sent an artifact to the browser, the next link to it within two
  minutes also goes to the browser, once, so that signing in there does not bring you back here.
- To always use the browser for such links, hold one and choose to open it in Safari.

If you used the app before this version, you stay signed in to your server
and keep its notifications after the update.

## When the server is updating

While a server restarts for an update, the app says **{{ brand }} is updating. This usually takes about a minute.** and waits. What you
see stays on the screen with a short line at the bottom; a screen that had nothing yet shows only that message. The app checks by itself and refreshes
the screen when the server is back. You stay signed in. Artifacts that are saved on the phone open meanwhile, and a message or comment you are writing
is kept. After about five minutes the app says that it is taking longer than usual and offers **Try again**.

## Notifications

After your first sign-in the app explains what notifications are for and then
asks iOS for permission. Allow them to be told when an agent answers or needs
your approval or answer, even when the app is closed. If you refuse, the app
works the same, you just do not get notifications; you can change your mind
later: choose **Turn on notifications** in the account menu (your profile
icon) or in **More** (it opens the iPhone's Settings when iOS has
already been told no).

Tapping a notification about a chat opens the **Team** tab on that conversation
or topic, at the card it is about; you answer there, never from the lock screen. A
notification about something else, such as an artifact or a workflow, opens it the
way it opens from **Needs you**; when it is no longer available or was already
handled, the app shows the full **Needs you** list on **Home** and says so. Opening an update this way marks
it as read.

Press and hold a notification about something that needs you for two choices:

- **Review** opens it, the same as tapping it.
- **Remind me in 5 min** shows the notification again in 5 minutes. When less than
  10 minutes are left to answer, it comes back halfway to that time instead, and
  with less than a minute left the notification simply stays. The reminder is
  removed once the phone learns that the matter was handled, or when you sign
  out. This is best effort: a phone that is offline can still show it, and iOS can
  show it a little late.

An approval that the server marks as safe to answer from the notification also
has **Approve** and **Deny** when you press and hold it, beside **Review**. The
phone has to be unlocked first. The answer goes to the server the notification
came from, and once the server took it a quiet **Sent to** notice names the
agent. That means the agent received your answer, not that the action is already
done. If the answer
cannot be sent (no connection, your sign-in ended, or the server did not answer
within about 20 seconds) the phone shows **Open {{ brand }} to check** instead and
does not try again. **Already answered — open to check** means someone answered
first, on the web or another device, and your answer was not used. **No longer
waiting** means the request ended before your answer arrived. An approval that
can send, share or delete something, or that the server could not classify,
keeps **Review** and **Remind me in 5 min**, like any other notification about
something that needs you.

Opening a notification does not ask for Face ID. Approving in the app takes one
tap only for {{ brand }}'s own actions that only read, and for the few reversible
personal actions that can also be approved from the notification (remembering a
personal note, following or unfollowing, snoozing a finding, marking a
notification read). Everything else - anything that sends, shares, deletes or
spends, a shell command, a change to files, a tool from another service, or a
request the server could not classify - asks for Face ID, Touch ID or the
phone's passcode first; nothing is sent if the
check is cancelled. On a phone
without a passcode such a request can only be approved on the web.

Under **Notifications** in the account menu choose, for each server, **Everything**
or **Only what needs me**. The choice appears once the server supports it and
returns to **Everything** when you sign out or someone else signs in to that server.

A notification for a chat you started on the web, outside an agent, opens that
chat in Safari. While
you are looking at the same conversation the app does not show a banner for
it. Notifications only arrive from a server whose administrator has set
them up; see [Push notifications on your iPhone](/documentation/push-notifications).
When you sign out of a server, the app stops receiving its notifications
and clears the ones it sent, even when the phone is offline at that moment.

When an approval or question is answered somewhere else - on the web, on
another phone - or times out, the app removes its notification. This is best
effort: iOS may hold back the silent message that does it, so a notification
can stay until you next open the app, which then clears the ones that are no
longer waiting. A notification that is removed this way while the phone is
locked takes only that notification with it; the others stay.

## Home

**Home** is the first tab, one page you scroll. Pull it down to refresh it.
Each part loads on its own, and a part this server does not offer is left out.

- **Needs you** shows up to three items waiting on you, each with its title,
  first line and age. Tap one to open it where you handle it. **Show all**
  opens the full **Needs you** list; its **Home** button brings you back.
- **Monitored indicators** shows up to four of the numbers you follow, with their
  value, the change since the previous value, their period, the metric, app,
  artifact query or usage number they come from and how old they are. A number that is out of date or has no value
  right now says so. A change against a previous value of zero shows the
  difference, not a percentage. New findings about these numbers show one line
  each; a finding counts as delivered to you only once its line was on screen
  while the app was open with nothing over it, and again when it changes. When indicator monitoring is off or follows nothing, the numbers you
  pinned to Home on the web show instead.
- **Today** lists today's meetings from your calendar and the issues assigned
  to you, when you connected them on the web. Tap one for a short brief of
  what changed since last time, with the sources it rests on and when it was
  prepared; briefs are prepared only when you ask, a few per minute. When a
  connection is missing or expired, a line says so with **Connect on the web**.

The app keeps the last Home it loaded on the phone, for this server and
account only, so without a connection it shows those values with
**Last loaded** and their age, for each part and for meetings and issues
separately. Signing out, signing in again as someone else
or a sign-in the server no longer accepts removes them.

The **Apps and more** menu on **Home** opens **Apps** and **More**.

## Asking {{ brand }}

The round **Ask {{ brand }}** button on **Home**, **Team** and
**Artifacts** opens a short message box. Write your question and press
**Send**: the app starts a new topic with {{ brand }}, your default agent,
sends the message there and opens it in **Team**. Nothing is created until you
press **Send**. In an artifact, **Ask {{ brand }}** in the artifact's toolbar does the same, and the
message carries the artifact's link so {{ brand }} knows what you are reading;
remove the link before sending if you do not want it. An artifact saved on the
phone carries its link even without a connection. If the connection drops while
the topic is being started, the app does not try again on its own: it asks you
to check **Team**, where the topic shows if it was created, before sending
again, and your text stays in the box. A message you type or dictate after
**Send** stays in the conversation's message box and is not sent with it. When topics are turned
off on this server, the box says that a new conversation cannot be started
from there.

## Needs you

The full **Needs you** list opens from **Show all** on **Home**. It lists the work still waiting on
you, the same as the **Needs you** section of your Inbox on the web, newest
first; pull it down to refresh it, and scroll down to load older items. The
number on the **Home** tab and on the app icon counts only the items that arrived or
came back since you last opened the full list, like the bell on the web, so it
clears when you open the full **Needs you** list while the items stay listed; the
three items on **Home** do not clear it. A dot marks the
new items until you go to another tab or server, from the second time you open
**Needs you** on this phone.

When another server you are signed in to has new items, a row at the top says so,
for example **3 new on agnes.example.com**. Tap it to switch to that server; only
opening its full **Needs you** list there clears its part of the number on the icon.

- An item that only points to an artifact to read opens the artifact in the app.
- An approval or a question waiting in a chat opens that agent's conversation
  or topic in the app, where you answer it. A chat that is not an agent
  conversation, or any chat while agent conversations are off, opens in Safari.
- Everything else you have to act on - a question from an agent working on a
  background task, a request for access to your artifact, an offer to take
  over an artifact, workflow approvals and tasks - opens in Safari, where the
  controls to answer it are.

Opening or reading an item does not clear it: it leaves the list once the work
is handled, by you or by someone else. When nothing waits on you the list says
**Nothing needs you right now**.

## Talking to an agent

The **Team** tab lists your agents. Choose one to open your main conversation with it. Pull the
list down to refresh it.

- **Topics.** If topics are on for this server, the agent's name in the header
  of the conversation is a menu: choose **Main conversation** or one of your
  open topics, or **New topic…** to start one with a title. A dot marks a topic
  with something you have not read. See
  [Topics with an agent](/documentation/agent-topics) for how topics work.
- **Sending.** Type your message and press the send button. The message is
  marked as sent once the server confirms it. If the connection drops before
  that, the app puts your text back in the box and tells you to check the
  conversation before you send it again; it never sends a message twice on its
  own. If the server saved your message but the agent did not receive
  it, the message stays in the conversation and the app says so; ask again in
  a new message if you still need the answer.
- **Stopping.** While the agent is answering, the send button becomes a stop
  button.
- **Approvals and questions.** When the agent asks for your OK or asks a
  question, a card appears in the conversation. An approval card shows the
  agent, the tool, what will happen and why. Your answer is sent once; the
  card shows that it is on its way until the agent confirms it.
- **Older messages.** Scroll to the top to load earlier messages.
- **Latest.** While an answer is being written the conversation follows it.
  Scroll up to read something earlier and it stays where you are; tap
  **Latest** to jump back to the newest message.
- **What the agent is doing.** While you wait, the line under the
  conversation says what the agent is busy with, for example *Looking up
  data…*, or *Thinking…*.

Opening a conversation marks what you have read, the same way as on the web.

Answers to messages you send from the iPhone are written for a phone screen:
the number or verdict first in one or two sentences, at most one chart, a
table cut to its top three rows, at most three suggested next steps, and the
source and age of the data. A long answer goes into an artifact with a short
summary and the link. Only the answers to your iPhone messages are shorter:
when you carry on in the same conversation on the web, the answers there look
as they always do.

### Dictating a message

Tap the microphone next to the message box and speak; the same microphone is in the **Ask** box. The text appears in the
box as you talk, after anything you already typed, and you can edit it before
you send. Only one dictation runs at a time: starting one stops the other. Nothing is sent until you press the send button, and dictation never
answers an approval or a question card.

- **Stopping.** Tap the microphone again. Dictation also stops after a few
  seconds of silence, after two minutes, when you leave the conversation or
  the app, when a call or another app takes the microphone, and when you switch
  accounts.
- **Language.** Dictation understands Czech or English. It starts in Czech if
  your iPhone's first language is Czech, otherwise in English; change it in
  **More** under **Dictation language**.
- **On the iPhone or on Apple's servers.** The app recognises speech on the
  iPhone whenever the iPhone can. On iOS 26 or later the first dictation in a
  language may download Apple's speech model; the microphone shows the
  progress. When the iPhone cannot recognise the chosen language itself, the
  app asks once for that language whether to send your voice to Apple's speech
  recognition servers or keep typing; change that answer in **More**. The app
  does not keep the audio.
- **Permissions.** The first time, iOS asks to let the app use the microphone
  and speech recognition. If you said no, the app shows a short note with a
  link to Settings.

### What an answer can show

Answers look the way they do on the web:

- **Pictures, diagrams and charts.** A picture the agent draws (SVG), a
  Mermaid diagram and a chart show as the picture itself, not as code. Tap a
  picture or diagram to see it full screen and pinch to zoom; press and hold
  it, or use the copy button, to copy its source. A chart has buttons to
  open it larger and to copy its data, which pastes as columns in Sheets
  and Excel. Pictures and diagrams are drawn on the iPhone, without loading
  anything from the internet. A diagram the app cannot draw shows its code
  instead.
- **Images.** An image stored on this instance shows in the answer. An image
  from another site is shown as a link with its description; tap it to open
  it in Safari.
- **Text.** Task lists show their checkboxes, lists keep the paragraphs and
  code inside them, and code blocks have a copy button and colours for SQL,
  Python, JavaScript and TypeScript, JSON, shell and YAML. Small icons the
  agent puts in its text show as icons.
- **Suggested next steps.** Under the newest answer, tap a suggestion to send
  it as your next message. A suggestion with a gap to fill in goes to the
  message box instead, so you can finish it first.
- **Sources.** An answer that names its sources ends with a short line, for
  example *3 sources · 1 assumption*. Tap it to see what the answer used,
  what it named without checking, and the assumptions it made.
- **Files.** Files the agent made in the answer are listed under it. Tap one
  to download it and share it or save it to Files.
- **Artifacts.** When the agent creates an artifact or publishes a new
  version, a card shows its title and version; tap it to read the artifact
  in the app. The artifacts the conversation worked with are also listed
  above the message box.

Your own messages show what came with them as small labels - attached
artifacts, uploaded files, a quoted passage, the item you asked about - with
only your words in the bubble.

Some parts of an answer still appear only on the web: generated views, answer
summary cards, tables and key numbers inside the steps, and the cards for
schedules, settings changes, secrets, connections, workflows, created agents
and hand-offs.

## Reading artifacts

The **Artifacts** tab is one page you scroll:

- **Continue** has the three artifacts you opened last, on the web or on this phone. **All** lists everything in your
  [Recently opened](/documentation/artifact-recently-opened) list by day, and says **Updated since you opened** when someone
  changed an artifact since. What you remove or clear there also leaves this list at its next refresh. An artifact you can reach only through a public link opens in Safari. On a server without that list it shows what you opened on this phone. Older versions of the app did not record what you opened.
- **Spaces** has four Spaces (six beside an open artifact on a wide screen), the ones you opened last first, with their number of artifacts. **All** lists every
  Space you can open and searches them by name. Hold a Space to save it for offline. The section is missing when this server has no Spaces.
- **The list** below: tap its name to choose **All**, **Mine**, **Shared with me**, **Watching** or **On this phone**. The app remembers
  the choice for each server. **Shared with me** has what was sent to you or to one of your groups, not what everyone can see.
  The arrows sort it by **Last edited**, **Created** or **Title**.

The funnel opens **Filters**: Space, Owner, Status, My label, Tag and Data, one value each. Tag lists the most used tags; type another one exactly to choose it. Nothing changes until you press
**Show results**; **Cancel** keeps the previous filters. Each active filter shows above the list, tap it to remove it.

Pull the page down to refresh it. **Search artifacts** searches titles, owners and text in the list you chose, with the same
filters; the best matches come first (the arrows change that) and each row shows the passage that matched, with the matched words in bold. In **All** without filters, artifacts
on this phone whose title matches come first. A match on a Page opens that Page. When nothing is found, **Search all artifacts** looks everywhere.

On a wide screen the page stays on the left and the artifact opens on the right; a Space shows its list on the left. Before you choose
anything, the right side offers the artifact you opened last. With the iPhone Duo half open like a laptop, the artifact is above the hinge and the list below it.

Choose an artifact to read it in the app. The menu with the list icon switches
between its **Home Page** and its other Pages, and the **More** menu shares its
reader link, opens it in Safari and, if saved copies are allowed, saves it on the phone. Ask {{ brand }},
editing and sharing settings stay on the web; comments are described below.
A link to another artifact, in an agent's answer or inside an artifact,
opens that artifact in the app, on the Page, version and section it points
to; tap **Back** to return to where you were. A link to an artifact on
another of your servers switches the app to that server and opens the
artifact there; **Back** then stays on that server, so use the account menu to
switch back. Sharing and opening in Safari
then use that version too. A Space that opens on its list of
artifacts shows that list in the app, whether you choose it in the
**Artifacts** tab, follow a link to it or pick its **Home Page** from the
menu: its groups, each artifact's cover and summary, more as you scroll, and
pull down to refresh. Tap an artifact to read it; **Back** returns to the
list. An artifact you do not have access to shows a lock; if you may ask for
access, tapping it opens the request in Safari. A link to an artifact, Page
or version you cannot open, and a link that leads to another site, opens in
Safari, and the artifact you were reading stays on screen. Links open only
when you tap them: an artifact cannot open one by itself. With VoiceOver,
Switch Control or a hardware keyboard, from the menu of a long press, and when
what you tapped is not itself a link to that address, for example a button, or
is a link to an artifact, Page or version you cannot open, the
app asks before it leaves, for example **Open example.com?**. After **Cancel** it does not ask again until
you touch the artifact or open it again. If a link does nothing, tap it on
the screen. Links that start with `http` instead of `https` do not open. If an
artifact does not load, press **Try again**. An artifact protected with a
password opens in the app only for its owner and its Editors; anyone else sees a
note with **Open in Safari**, where they unlock it with the password.

### Reading without a connection

Saved copies are off until an admin of this server turns them on. While they are off, or
when the server is too old to say, the app does not offer to save and shows **On this
phone** only if you already have saved copies. Each of your servers decides for itself.

Swipe an artifact's row to the right, in any list, in search results or in a Space: an arrow appears, and when it is
filled, lift your finger and the artifact is saved. Lift it earlier and nothing happens. You can also hold the row and choose **Save for
offline**, or open the artifact and choose it in its **More** menu. The row says when it is saving and, if it could not save, why;
a mark then shows that it is saved. To remove it, swipe its row to the left and tap **Remove from this phone**; the app asks first. The app saves the version you can read now, with all its Pages, its images, fonts and
chart libraries. The menu's icon is then an arrow; the menu says how large the saved copy is and offers **Remove from
this phone**. **Save for offline** is offered for a saved artifact only when its copy is locked because the artifact or its sharing changed,
when a newer version cannot replace it by itself now (mobile data, Low Data Mode, Low Power Mode), or when artifacts of a saved Space list are
not saved. **On this phone**, in the menu of the list, shows everything you saved. Without a connection to the server the tab shows only what is on the phone: **Continue**, **Spaces** and the
list keep what you can open, **As of** says how old the information is, and search looks only at titles on this phone. With a connection it returns to the list you chose. While you read an older version, saving is not offered: only the
current version can be saved.

The app also keeps what you opened in the last 14 days by itself, under **Recently read**, below **Saved by you**:
every artifact you opened on the web or on this phone, with all its Pages. What you opened on the web comes from your own
[Recently opened](/documentation/artifact-recently-opened) list, so it needs a server that keeps that list; without it only
what you read in the app is kept. An artifact you open in the app with a connection goes to that list too, so it also reaches your other phone; a copy you
open without a connection does not. Being saved, checked or updated by the app is never an opening.
In the app an artifact counts as read when a Page loaded from the server and stayed open for 5 seconds. The app reads the list
when you open it or come back to it, when you get back on Wi-Fi, and every 15 minutes while it is open,
and saves the artifacts one after another, the newest opening first. Only the 100 newest entries of the list are read.
An artifact may not be saved yet, and the app does not say when it could not save one.
The version saved is the current one, so it can be newer than the one you read if a new version came out in between.
What cannot be saved by you is not saved by itself either.

- It happens only while the app is open, on Wi-Fi, outside Low Data Mode and Low Power Mode, and stops
  when that ends. iOS encrypts the files while the phone is locked, so nothing is saved in the background.
  On mobile data only the Page you read in the app is kept, and only while the saved copy is
  at most 5 MB; the interactive parts are then not checked, so some can be missing. The rest of that artifact comes by itself
  on Wi-Fi when this server keeps the Recently opened list, otherwise the next time you read it there.
- A recently read artifact is kept for 14 days after you last opened it, on the web or on this phone;
  every opening starts the 14 days again, and its row says until when, for example **kept until 9 Dec**. It is removed at the next connection after 14 days without opening:
  the days are counted by the server's clock, so a wrong clock on the phone removes nothing early, and without a connection nothing is removed
  for its age. The days after an opening on the phone count from the app's next check or save with the server, so an artifact you opened without a connection stays up to 14 days after the phone connects again. The date in the row is the phone's estimate.
  An entry that is no longer in your Recently opened list removes nothing from the phone.
- For each server and person at most 1 GB is kept: a newly opened one takes the place of the ones you have not opened for the longest
  time. What you opened later is never removed to make room for something you opened earlier; that one is then not saved. One you are reading from the phone and one you saved are never removed this way.
- What you remove from the phone, one by one or with **Remove recently read** or **Remove all**, does not come back by itself
  until you open the artifact again. The Recently opened list counts openings on the web less than about a minute apart once, so
  opening it again on the web that soon after the previous opening does not bring it back; a later opening does. Without a connection since the app started, the app takes the moment it next connects as the moment
  you removed it. Signing out forgets this.
- It is checked with the server like any saved copy, so after 14 days without a check it is locked, says so in its row, and opens again after the next check.
- A passcode on the phone is needed here too. **Offline** under **More** says when nothing can be saved now and why.
- When a save stops because the connection dropped, you left the app or Low Power Mode started, the app tries again
  by itself while it runs.
- **Save for offline**, in the menu of the artifact or when you swipe its row to the right, saves all its Pages and moves it to
  **Saved by you**. Automatic saving never changes an artifact you saved.

**More** → **Offline** shows once saving is offered in this session or something is saved. **Save what I read** turns automatic saving off for this server
and this account; the app asks whether to remove what is under **Recently read** too, and removes nothing
else. The choice is remembered on this phone, also after you sign out. It covers what you opened on the web too. While it is off, recently read artifacts that stay are still checked, but newer versions are not downloaded. The same place shows how much space both
groups use, and has **Remove recently read** and **Remove all**.

With a connection the app always opens the current version. When the server
cannot be reached, or does not answer within 4 seconds (a page that is already loading
is not interrupted), it opens the saved copy and
says which version it is and when it was last checked. If the server answers later,
the page on screen stays and you can press **Update**; if the answer is that
you may no longer read the artifact, the saved copy closes at once and is removed when the server confirms it.

What a saved copy cannot do:

- A saved artifact can lack something a script asks for only later, after a tap for example.
- Video and audio, attached files, frames, live data and forms do not work in it.
  Pages that are sheets are left out and listed.
- A saved copy cannot send data to a network, even when the phone is online; a script
  may make an empty connection inside the phone. A link to another saved artifact or Page opens the
  saved one; a link to one that is not saved says so. A link to another site always
  asks first and shows the whole address; it asks only after you touched the page, or
  while VoiceOver, Switch Control or a hardware keyboard is in use.

Comments are saved with each saved Page: the app reads them when it saves the artifact, with its checks (at most
once an hour) and when you open the artifact with a connection. Without a connection the speech bubble shows them
with **Comments from …, read only**, with their replies, and the passages of the comments on the version you see are
marked; comments on another version are listed without a mark. At most 500 comments, open ones first, and 2 MB for a
Page (8 MB for an artifact) are saved; the app says how many more are only online. They count in the sizes
the app shows. When you may no longer read the comments, they are removed. They are read only while the app is open and never in Low Data Mode; for what the app
saved by itself also not on mobile data and not in Low Power Mode. Comments that were read for an older version say **from version …**
until they are refreshed. When the comments of an artifact take more than 8 MB, none are kept and the app says so.
With a connection the panel switches to the current comments, also while a saved copy is on screen.

You can write without a connection: a comment on the document or on a passage you select, or a reply. Press **Send** and
it says **Sends when you are online**: the app posts it by itself, oldest first, while the app is open, has a connection
and you are signed in as the same person on the same server, also when you have since removed the saved copy. What you only typed, and what an older version of
the app saved for later, says **Not sent** and is posted only after you press **Send** or **Post**. One comment is kept for the whole document, one for each
passage and one reply for each comment. It is posted on the version you wrote it on. A short notice says when it was posted, and the comment shows among the others.
A passage comment you sent is marked in the text at once, also offline, with a lighter mark and a dashed underline until it is posted; tap it to open the comment. The comments button at the top changes while something waits.

Until then you can change or discard a waiting comment: open it, or swipe its row or hold it. A changed one waits for **Send** again
and keeps its place in the order. While the app is posting it you cannot change or discard it. Waiting comments are listed in the
artifact's comments, with their number in its row in **On this phone**, and all of them under **More**. A row says what happened:

- **May not have been sent**: the connection was lost before the server answered. The app only looks whether it
  arrived and never posts it a second time by itself; open it to check and to post it. When
  it may no longer read the comments there, the row says why and the app stops looking.
- A reason, for example that commenting is no longer open to you, the artifact is in the trash, the version or the passage is
  gone, or the server no longer offers saved copies: the text is kept and the app stops trying. Open it to change it and press **Post**, or copy its text under **More**. When the passage is
  no longer in the text, you choose whether to comment on the whole document with the quote, keep it or discard it.
- **Too many comments for now**: the app tries again later by itself.

Waiting comments are removed when you post or discard them and when you sign out of that server; the question before signing out says how many.
One you pressed **Send** on never expires; one that says **Not sent** and was never sent is removed 30 days after you last changed it.

A Space that opens on its list is saved with **Save for offline** in its **More** menu, or with a swipe: the list, and every artifact in
it that you can read and that can be saved, one after another, at most 100. The Space shows **Saving 8 of 14**; you can stop, and **Save for offline**
continues later with what is missing. **What is not saved** names the others and why. A Space inside the Space is
not saved with it. A Space whose home is a written page is saved like any artifact, without the artifacts in it. On mobile data or in Low Data Mode the app asks first, and again when the artifacts need more than 500 MB.
Saved artifacts of a Space are ordinary saved copies: removing the list removes only the list.
Its artifacts stay until you remove them one by one, with a swipe, or with **Remove all** under **More** → **Offline**. A title you cannot open is kept in the list as a title only.
Without a connection the Space opens its saved list; the artifacts that are not saved say so. The list is refreshed with the checks.
A Space is never saved with its artifacts by itself; a Space whose home is a written page is kept like any artifact you opened.

Artifacts protected with a password, artifacts with live data and sheets cannot be saved. Saving also needs a passcode on the phone
and 500 MB of free space. An artifact with a page over 16 MB, or with something in it
that looks like a sign-in token, is not saved, nor one over 200 MB in total; of its images
up to 50 MB together are. A saved page that does not finish within 15 seconds shows what it has.

When you open the app, when the connection or Wi-Fi returns, and every hour while the app stays open, it checks the saved copies with the
server, at most 25 at a time (the next ones 5 minutes later), the one checked longest ago first, each at most once an hour. A copy of an artifact you can no longer read, that went to
the trash, got a password or live data, is removed; when its sharing changed or it went
back to an older version, the copy is locked, and the app saves it again by itself on Wi-Fi while it is open, when you may still read it; a newer version replaces
the old one once it is complete. When less of the current version can be saved than of the copy you have, the copy stays and says **Update available**. On mobile data, in Low Data Mode and in Low Power Mode the copy
only says **Update available**, and you choose **Save for offline** yourself, or it updates on Wi-Fi. An answer that is not from the
server, such as the sign-in page of a Wi-Fi network, neither counts as a check nor removes anything. A
Page that was removed is removed from the copy. A copy that could not be checked for
14 days, or whose artifact has expired, is locked, and so are all copies of a server as soon as your
sign-in to it has ended; after 30 days it is removed, and when the app starts again after your
sign-in has ended, the copies of that server are removed at once. Moving
the phone's clock back by more than an hour from the latest time the app noted (while it runs, and
when it goes to the background) locks the copies until the next check. This is a rule the app
keeps, not a technical guarantee against someone who controls the phone.

When an admin turns saved copies off, the app stops saving, and locks and deletes every
copy from that server at its next check. A phone without a connection cannot learn about
it, so until it connects its copies still open for up to 14 days after their last check.
Turning saved copies on again brings none of those you saved back: save them again. What you opened in the last 14 days may be kept again. A server that cannot be
reached or answers with an error never counts as turned off.

Saved copies are encrypted by the phone while it is locked, are not part of its
backups, and are kept per server and per person. Signing out, signing in as someone
else and an expired sign-in remove them.

### Comments on an artifact

While you read an artifact, the speech bubble at the top opens the comments of
the Page you are reading; it is filled when some of them are open, and **Open**
in the panel says how many. On the open iPhone Duo, and on a large iPhone held
sideways, the comments take the place of the list in its column, so the artifact
stays in full view: you can scroll it, select another passage to comment on, or
tap a marked one while they are open. **Done** brings the list back as it was.
Elsewhere they open in a panel over the artifact. Opening or closing the iPhone
Duo keeps the comment you are on and what you have written.
Comments on a passage and comments on the whole document are listed separately,
newest first, and you can switch between **Open**, **Addressed** and
**Dismissed**. When the app says **You see only your comments**, the author
does not show everyone's comments, so there can be others. **This passage has
changed** marks a comment whose quote can no longer be found in the current version.

To comment on a passage, select its text and press **Comment** at the bottom of
the screen. The quote you chose is shown above the box, with the comments
already on that passage, so you can reply instead. Without selecting, open the
comments, choose **Comment on a phrase** and type words that appear once in the
text you see. If the server does not find the quote in that version, the app offers to
comment on the whole document with the quote in the text. Passages with an open
comment are marked in the text; tap one to open its comment (a link or a button
in the text still does its own thing). **Show in text** in a comment scrolls to
its passage. A passage that is missing from the text on screen, or that appears
more than once, is not marked and its comment says so. A comment on a passage
that you have not posted is listed under **Unsent on passages**. In a very long
artifact passages are not marked, and **Comment** puts the quote into a comment
on the whole document. Marks need iOS 17.2 or later.

A link to a comment opens the artifact with that comment; when the comment
cannot be found, the list of comments opens.

Choose a comment to read its replies and to reply. **Comment on the whole
document** writes a new one; the line above the box says which artifact, Page
and version it is about. Type `@` and the first letters of a name to mention
someone who can read the comment; the people you mention show as labels you can
remove. Nothing is sent until you press **Post**, or **Send** without a connection. Pictures in comments are not
shown in the app, and a link asks before it opens.

An Editor can choose **Mark addressed** (in the current version, with an
optional note), **Dismiss** or **Reopen**; you can **Withdraw** your own open
comment. Deleting a comment and adding pictures stay on the web.

A comment you have not posted is kept on this iPhone until you post it or sign
out of that server, or for 30 days after you last changed it; one you pressed **Send**
on without a connection has no such limit. If the connection
drops while a comment is being posted, the app checks whether it arrived
instead of sending it again, and says what it found; **Try again** checks once
more first. If you may not comment, the app shows the comments you can see
without a box to write in.

## Opening apps

**Apps**, in the **Apps and more** menu on **Home**, lists the apps you can open, with the same **All**, **Mine**
and **Shared with me** choice and a **Search apps** box. Choosing an app opens
it in Safari. The first time, Safari may ask you to sign in to this server:
the app's sign-in is not shared with Safari, so you sign in there once, the
same way as on your computer. An app
that is stopped, failed or not deployed yet is shown greyed out with its
state and cannot be opened until its owner deploys it again. A linked app
whose address does not start with `https` is also shown greyed out: the
iPhone app opens only `https` addresses, so open that app from your computer.

The **Artifacts** tab and **Apps** appear only when artifacts or apps are on
for this server.

## More

**More**, in the **Apps and more** menu on **Home**, shows the account you are signed in with and this
server's address. **Open {{ brand }} in Safari** opens the server's home
page; the rows under **On the web** open Settings, your Inbox, your Library,
Knowledge, Workflows, Channels, the Documentation and What's new in Safari
with one tap. Safari may ask you to sign in to this server once, because the
app's sign-in is not shared with Safari. **Dictation language** chooses
Czech or English for dictating messages. **Sign out** is at the bottom.

## When the connection drops

The app keeps a live connection only while it is open on screen. When you
switch away from it, the connection closes; when you come back, the app loads
the conversation again and reconnects. If the network is gone, a
**Reconnecting…** line and then **Offline** appear above the conversation, and the app
keeps trying.

Sometimes the server can no longer continue a conversation, for example when its
plugin access has changed. The app then keeps the conversation readable but turns
off the message box, shows the server's explanation above it and stops trying to
reconnect. Start a new topic, from the notice or from the topics menu, to keep working
with the same agent; a message the server did not take moves with you into that new
topic. If topics are switched off on your server, an administrator needs to turn
them on before you can start a new conversation with this agent in the app. When the
server only could not start the conversation this time, the app shows why and stops
retrying on its own; tap **Retry** when you want to try again.

## Signing out

Choose **Sign out** in **More**, or open the account menu (your
profile icon) on the Home, Needs you, Team, Artifacts or Apps list and choose
**Sign out** (**Sign out of** the server, when you use several). It signs
you out of the server on screen only. The app
asks the server to revoke its token and removes it from the iPhone either way,
together with that server's notifications; the other servers stay signed
in and keep notifying you. When you sign out of the last one, the app tells
iOS to stop delivering notifications until you sign in again and returns to
the first sign-in screen. If the app cannot save what it needs to finish
signing out, it says **Could not sign out** and stays signed in to that server;
try again. If you sign out of a server while the phone is
offline, or the server cannot be reached, that server may keep sending
notifications for a while. The app asks it again to revoke the token and stop
each time you open it or bring it back to the foreground, waiting longer
between attempts, until the server confirms the revocation, no longer accepts
the token, or the token expires; while you have the app open it
does not show those notifications and it clears the ones from that server when
it next tries. This is best effort: if notifications from a server you signed
out of keep arriving, revoke the app's token on that server's
[Settings › API & CLI](/settings/api) page or remove the phone as described in
[Push notifications on your iPhone](/documentation/push-notifications).
If the server could not confirm the revocation, the app tells you and keeps
trying; to revoke it at once, do it yourself on [Settings › API & CLI](/settings/api), under **Personal
access tokens**.

## If something does not work

- **Agents are off on this server.** Agent profiles or agent conversations
  are switched off; ask an administrator.
- **You do not have access to chat.** Your account can sign in but is not
  allowed to chat; ask an administrator for access. Signing in again does not
  change this.
- **Topics are missing.** Topics are switched off on this server; your main
  conversation with each agent still works.

## Tips

- Use a topic per matter you follow on the go, so you can catch up on one of
  them without scrolling through everything else.
- Long tool output stays folded under **Steps**; open it only when you want to
  check how the agent got its answer.

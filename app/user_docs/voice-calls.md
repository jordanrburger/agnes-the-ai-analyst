---
title: Calling an agent
summary: Talk to an agent out loud, from its card in the browser or by dialling its phone number, and find the transcript in your chats afterwards.
section: Building with Agnes
order: 15
requires: voice_calls
---

## What it is

You can talk to an agent the way you would call a colleague: from the
agent's card on [Agents](/agents) in your browser, or by dialling the phone
number the agent's owner gave it. The agent picks up, says that it is an AI
assistant, and holds a spoken conversation in Czech or English. When you hang
up, the transcript and a short summary appear in your chat list, and you can
carry on in text from there.

In a call the agent speaks with the same instructions it follows in chat, but
it cannot look up data, run queries or use tools. Ask it to reason with you,
not to fetch numbers. When its instructions describe a person, for example a
manager's working manual, the agent answers the way that person most likely
would, as a sparring partner. It never claims to be them and never decides or
approves anything on their behalf. When you say goodbye, the agent says
goodbye too and hangs up.

This feature is **experimental** and needs a Postgres-backed {{ brand }}
instance. An admin turns it on and sets it up; an agent's owner then decides
whether that agent takes calls.

## Calling from the browser

1. Open [Agents](/agents) and choose **Call** on the agent's card, or open a
   chat with the agent in [Chat](/chat) and choose the phone button beside
   **Send**. The button appears only on agents that take calls.
2. The first time, your browser asks for the microphone. Allow it.
3. You hear it ring, then the agent picks up and greets you.
4. Talk normally. You can interrupt the agent while it speaks; it stops and
   listens. **Mute** silences your microphone; **Hang up** ends the call.

### Calling from a chat you are in

When you choose the phone button inside a chat that already has messages, the
call belongs to that chat. The agent hears the latest messages of the
conversation as background, so you do not have to repeat yourself. When you
hang up, the transcript and summary appear in the same chat, and the next
message you type goes on from the call. You can write, call, and write again in
one conversation. Calling from [Agents](/agents), from an empty chat, or by
phone starts a new chat for the call instead. An admin can change how much of
the chat the agent hears in the server settings.

A browser call lives in the page you started it from. Reloading or closing
that page ends the call.

## Calling by phone

Dial the agent's phone number (ask its owner for it). {{ brand }} recognises
you by the number you call from, so there is nothing to type, which makes it
work hands-free, for example from a car. Before your first phone call,
register your number (below). A call from a number nobody has registered
hears how to register and then ends.

If you have [Agents](/agents) or [Chat](/chat) open while you are on a phone
call, the page shows the call as it happens, and still does after a reload.
When the call ends, choose **Open transcript** there to go straight to it.

## Calling through the switchboard

Your admin may set up one switchboard number that reaches every agent taking
calls. Every such agent has a four-digit **agent extension** that never
changes. Dial the switchboard; as soon as the line is answered it asks for the
code, and you can type the extension on the keypad right away, even while the
request is still being spoken. If you type nothing, you are asked once more;
if you still type nothing, the call ends.

A code that does not lead to an agent you may call is answered "not found",
whether the agent does not exist, does not take calls, or is not shared with
you. After three wrong codes the call ends, and too many wrong codes in an
hour from your number stop the switchboard answering you for a while.

**Save it as a contact.** An agent's owner sees a dial string such as
`+420 228 000 000,,1234` and an **Add to contacts** button in the agent's
settings. The two commas make your phone wait a few seconds after the call is
answered and then type the extension for you, so calling the agent is one tap.
If your phone does not understand the commas, save the switchboard number and
type the extension yourself after the call is answered.

## Agents that ask for a PIN

An agent's owner can require a personal **phone PIN** from everyone who phones
that agent. Calling it, through the switchboard or its own number, you are
asked to enter your PIN followed by **#** before the agent picks up. Browser
calls never ask for it, because you are already signed in.

Set your PIN on your [notification settings](/settings/notifications) under **Phone numbers**, in
**Phone PIN**: four to six digits, then **Set PIN**. **Change PIN** replaces
it and **Remove PIN** deletes it; {{ brand }} stores only a scrambled form of
it, never the digits.

- Without a PIN, a PIN-protected agent tells you to set one and hangs up.
- Three wrong PINs in one call end the call.
- Ten wrong PINs in a day lock your phone access to every PIN-protected agent.
  Set a new PIN on your profile to unlock it.

You can add the PIN to a saved contact after the extension, for example
`+420 228 000 000,,1234,,4826#`. Anyone who can use your phone can then use
it too, so only do this on a phone that is yours alone.

## Registering your phone number

1. Open your [notification settings](/settings/notifications) and find **Phone numbers**.
2. Enter your number in international format, starting with `+` and the
   country code, and choose **Verify by call**.
3. {{ brand }} calls that number and, after a short pause, reads a six-digit
   code slowly in your preferred language (English if you have not chosen
   one), digit by digit, three times. Type the code into
   **Verification code** and choose **Confirm** within 10 minutes.

A few rules keep this safe:

- Five wrong codes cancel the verification; request a new call.
- You can request at most three verification calls a day.
- A number belongs to one person. If someone else has already registered it,
  you are told so.
- **Remove** next to a number stops calls from it reaching agents as you at
  once.

## Choosing your language

On the [Notifications settings](/settings/notifications) page, the **Language** setting in the
**Phone numbers** section sets the language you want to hear: **Czech**, **English**, or **Not set**.
It is used for the verification call and for calls with agents.

In a call with an agent, the language is chosen in this order:

1. The language the agent's owner set for the agent, if it is not automatic.
2. Your preferred language.
3. Your browser's language for a browser call, or Czech for a call from a
   `+420` number. Otherwise English.

## After the call

Your chat list gets a conversation named after the agent and the call
length, for example "Call with Planning coach · 8 min". It holds the
transcript and, a little later, a summary of up to five lines. Send a message
there to continue with the agent in text.

## Limits

Your admin sets how long a call may last and how many minutes a day you and
each agent may use. When a call nears its end, the agent says so and then
says goodbye. When too many calls are running, or the minutes are used up, you
are told the line is busy; try again later.

## Privacy

- **A call is yours alone.** Only you see that you are on a call, and only
  you get the transcript and the summary. The agent's owner sees how many
  calls the agent had and how many minutes they took, never who called or
  what was said.
- **No audio recording.** {{ brand }} keeps the text of what was said, not
  the sound.
- **Where the audio goes.** Your voice is sent to the speech model your
  instance uses; a phone call also passes through the telephone carrier.
- **What is logged.** Like other actions, a call leaves an audit record: who
  called which agent, when, how long, and for a phone call the number it came
  from. The content of the call is not in it.

See [Privacy and your data](/documentation/privacy-and-your-data) for how
chats are kept in general.

## A call you did not make

Because a phone call is recognised by its calling number, a call can be made
to look as if it came from your number. Your [notification settings](/settings/notifications) lists
**Recent phone calls** from your numbers. If one of them was not you, choose
**I did not make this call**: its transcript and chat are deleted and the
report is recorded for your admin.

## Instructions from an artifact

This is part of voice calls: it is available only while your admin has voice
calls turned on. An agent's owner can make the agent follow an artifact instead of the
instructions typed into the agent: in the agent's settings, choose **From an
artifact** under **Instructions from artifact**. The agent then follows the
artifact's latest version in chat and in calls, and each call keeps the
version it started with. The agent's settings list the artifact's Editors,
because they are the people who can change how the agent behaves. The owner
must be able to read the artifact; it does not need to be added to the
agent's data, and the agent cannot browse it through its tools.

To use such an agent, in a call or in chat, you need to be able to read that
artifact yourself. If you cannot, you are told you do not have access to the
agent's instructions, without the artifact being named. If the artifact is
deleted or the agent's owner can no longer read it, the agent stops taking calls and
new chats with it are refused with a message that its instructions are
unavailable, until the owner fixes it.

## For agent owners

In the agent's settings, **Voice calls** turns calls on or off for that
agent, picks its voice and language, and sets the phone number that reaches
it. The number has to be one your admin has set up with the telephone
carrier, and one number reaches one agent. The same place shows how many
calls the agent had this month and how many minutes they used.

Once calls are turned on, the same place shows the agent's extension and,
when your admin has set up a switchboard, the dial string with **Copy dial
string** and **Add to contacts**. Share them with the people who should call
the agent. **Ask phone callers for their personal PIN** makes every phone call
to the agent ask for the caller's phone PIN.

From the {{ brand }} CLI, the same settings are:

```bash
agnes agent voice-settings <slug>                        # settings and this month's usage
agnes agent voice-settings <slug> --enabled --language cs --twilio-number +15555550100
agnes agent voice-settings <slug> --disabled
agnes agent voice-settings <slug> --require-pin          # ask phone callers for their PIN
agnes agent instruction-artifact <slug>                  # where the instructions come from
agnes agent instruction-artifact <slug> --set <artifact-id>
agnes agent instruction-artifact <slug> --clear          # back to the typed instructions
```

## Calls a workflow places

When your admin has turned on workflow phone calls, a [workflow](/documentation/workflows) can have an agent ring a
person and ask a few questions, after someone approves the exact call. The agent opens by saying it is an AI assistant
calling on behalf of the workflow's owner and that a written transcript is kept; it does not record the audio. The
owner finds the transcript in their chat list like any other call. The agent lets the person speak first: it
listens for a few seconds, and if nobody says anything it asks whether they can hear it, then gives its opening, which
ends by asking whether now is a good time. It waits for the answer, and if the person declines it apologises and ends
the call without asking its questions. In Czech it uses the grammatical gender of its voice (for example "asistentka"
for a female voice). The agent needs voice calls turned on in its
settings and a number to ring from: its own phone number, or the number your admin set for phone verification.

## Tips

- Say what you want in the first sentence, as you would on a real call.
- On a speakerphone or a laptop's speakers, use headphones if the agent
  keeps stopping: it may be hearing itself.
- To pick up where a call left off, open its conversation in your chat list
  and type.

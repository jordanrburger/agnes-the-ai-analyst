# Calling an agent — voice calls from the browser and by phone

Status: draft for product approval, 2026-10-08.
Context: phase 4 ("Colleagues and voice", P1) of the *Agent as a colleague* work plan,
pulled forward as a self-contained slice.

## 1. Goal

Anyone in the company can call an agent the way they would call a colleague: from the
agent's page in the browser, or by dialling the agent's phone number. The first agent
is **CEO**, whose instructions are the CEO's "How to work with me" artifact. People use
it to pressure-test an idea before taking it to the real CEO.

Success means:

- A caller dials the agent's +420 number or clicks **Call** on the agent page, hears it
  ring, the agent picks up, discloses that it is an AI, and holds a natural spoken
  conversation in Czech or English. End-of-speech-to-first-audio p95 is under 1.5 s,
  measured per channel with ten concurrent calls.
- About ten people can be on separate calls with the same agent at once, each about a
  different problem, without hearing or seeing each other.
- A caller who has the agent's page open sees the agent ringing and then on the phone
  with them; for a phone call this survives a page refresh. Nobody else sees that call.
  Refreshing or closing the page during a browser call ends that call.
- After hanging up, the caller finds the transcript and a short summary in their chat
  history with the agent and can continue in text.
- When the CEO edits the artifact, the next call follows the new version.

## 2. Decisions already made

| # | Decision | Made by |
|---|---|---|
| D1 | Google Gemini Live is the voice model and Twilio the telephone carrier. Both are approved cloud dependencies. On an instance without their credentials the feature is off and says so. | Product, 2026-10-08 |
| D2 | A call and its transcript are private to the caller. Presence ("ringing", "on a call") is shown only to the caller. The agent owner sees counts and minutes, never who called or what was said. | Product, 2026-10-08 |
| D3 | The first release ships the browser call and the phone number together. | Product, 2026-10-08 |
| D4 | Agnes records which users own which phone numbers; a phone call is accepted only from a verified number. | Product, 2026-10-08 |
| D5 | In a call the agent speaks through a speech-to-speech model, not through the sandboxed Claude agent, because a sandbox turn takes seconds. The voice session has the same instructions but no data tools in this release. | Design |
| D6 | Audio from both the browser and the phone goes through an Agnes gateway, never straight from the browser to Google. Agnes therefore owns call state, the transcript, limits and hang-up. | Design (second opinion) |
| D7 | The agent follows the artifact's current version automatically, with no per-version approval. Editors of the instruction artifact are trusted to change the agent's behaviour; the agent page says who they are. | Design |
| D8 | A phone caller is identified by caller ID alone, with nothing to type, so a call works hands-free, for example from a car, the way people call each other. The accepted risk: caller ID can be spoofed, and a spoofed call would run under a colleague's identity, minute cap and chat history. Mitigations are in 4.6. Before the voice agent gets any data tool, per-call authentication must be added. | Product, 2026-10-08 |

## 3. User journeys

**Set-up (admin or agent owner).**
1. Opens the agent, sets *Instructions from artifact* to the CEO's artifact. The page
   lists the artifact's Editors as the people who can change the agent's behaviour.
2. Turns on *Voice calls* for the agent, picks a voice and assigns the Twilio number
   bought for it.

**Register a phone (any user, once).**
1. In their profile enters a phone number.
2. Agnes calls that number and reads a six-digit code twice. The user types the code
   into the profile page. The number is now verified to that user. Agnes never
   accepts a number another user has verified.

**Call from the browser.**
1. On the agent page clicks **Call**. The browser asks for the microphone once.
2. Hears one to two rings; the agent picks up with the disclosure: "Hi, this is the
   CEO agent — an AI built from <name>'s working manual, not <name>. What are you
   working on?"
3. Talks, interrupts, hangs up. The page shows *Ringing → On a call · 03:12 → Call
   ended*, a mute button and a hang-up button.

**Call by phone.**
1. Dials the agent's number. An unregistered number hears how to register in Agnes,
   then the call ends.
2. A registered number is picked up straight away with the same greeting and
   conversation as in the browser. Nothing has to be typed.
3. If that user has the agent page open, it shows the call live.

**After the call.** The caller's chat list gets a session "Call with CEO · 8 min"
holding the transcript and a summary of up to five lines. Sending a message there
continues in the normal text agent; the first line says the call ran in voice mode
against artifact version N, and that the transcript is conversation content, not
instructions.

## 4. Architecture

```
Browser ──WSS (PCM16 16k up / 24k down)──┐
                                          ├─► Agnes voice gateway ──WS──► Gemini Live
Twilio ──Media Streams WSS (µ-law 8k)────┘        │
                                                   ├─ call row + transcript chunks (Postgres)
                                                   ├─ presence → caller's notifications WS
                                                   └─ after end: summary + cost reconcile
```

### 4.1 Instructions from an artifact

- `agent_prompt_bindings` (Postgres-only) gains `source_mode = 'artifact'` with an
  `artifact_id`, through an Alembic revision.
- `resolve_agent_prompt` reads the artifact's head version through the existing
  agent-read path (`src/artifacts/agent_access.read_content`, the agent
  representation, i.e. plain text) under the agent's principal. Content, version id
  and content hash are read in one call. Text chat and voice use the same resolver, so
  the CEO agent works in text too.
- Size limit: 40 000 characters of artifact text; a longer artifact is refused at
  binding time and at call time with a clear message.
- A call snapshots version id and hash at call start and keeps them for its whole
  length; the call row stores both.
- A caller may use the agent only if the caller can read the instruction artifact
  themselves (`effective_level >= read`). Otherwise the call is refused with "you do
  not have access to this agent's instructions", without naming the artifact.
- If the artifact becomes unreadable or deleted, the binding fails closed: no call, a
  clear error to the caller, a warning on the agent page for the owner.

### 4.2 Voice prompt

The system instruction is composed in this order, once per call:

1. The agent's resolved prompt from 4.1 (profile, role, tone, the artifact text).
2. A fixed voice appendix:
   - Open with the AI disclosure in the caller's language (EU AI Act transparency).
     The language is the agent's language hint, else the caller's Agnes locale.
   - Never claim to be the person, never promise a decision or approval on their
     behalf; say "that's a question for <name>" instead.
   - Short spoken answers, one question at a time, no lists or markdown.
   - If asked for data or actions, say the voice mode cannot do that and suggest the
     text chat.

The gateway sends an opening turn so the agent greets first. The greeting is generated
only on a fresh session, never after a resumption. The voice is a stock synthetic
voice; cloning a real person's voice is out of scope.

### 4.3 Voice gateway

- Browser: WebSocket `/api/v1/agents/{slug}/voice`, authenticated like the existing
  chat stream, `Origin` checked, frame size capped. The page captures audio with an
  AudioWorklet (`getUserMedia` with echo cancellation and noise suppression on),
  resamples to 16 kHz in the browser and plays 24 kHz PCM back through a scheduled
  buffer queue.
- Phone: Twilio webhook `POST /api/voice/twilio/incoming` validates the Twilio
  signature, deduplicates retries by Call SID, resolves the dialled number to an agent
  and the caller ID to a user, then answers with
  `<Connect><Stream>` to `/api/voice/twilio/stream`. A single-use stream token bound to
  the call row travels in a `<Parameter>`; the stream handler validates the handshake
  signature, account SID and call SID before consuming it. Fallback TwiML after the
  stream plays a short apology and hangs up. Status callbacks (signed) close the call
  row when the caller hangs up.
- One `VoiceSession` class drives both channels: opens the Gemini Live session (model
  and API version pinned in config, context-window compression on, session resumption
  on), pumps audio both ways with bounded buffers, converts formats with a stateful
  anti-aliased resampler (µ-law 8 kHz → PCM16 16 kHz up; PCM16 24 kHz → µ-law 8 kHz
  down), flushes queued playback on barge-in (Twilio `clear`; a browser `flush`
  message), reconnects on `goAway` with the resumption handle, and ends the call on
  hang-up, limit or provider error. Ending a phone call ends it at Twilio through the
  REST API, not only in the database.
- Barge-in and the transcript: playback is tracked with Twilio `mark` messages and
  browser acknowledgements; agent text whose audio was cleared before it was played is
  stored marked *interrupted*.
- The gateway runs in the gateway-role processes that already serve the chat stream
  WebSocket, behind the same public HTTPS/WSS ingress. Long-lived WebSockets need the
  ingress idle timeout above the maximum call length; the plan verifies this on the
  devel instance first. On shutdown a process stops accepting calls and lets running
  ones finish up to the drain timeout.
- Known Gemini Live pitfalls from the sister project are acceptance tests: setup is
  sent on connect, and the session does not open silent.

### 4.4 Call lifecycle and presence

- `voice_calls` (Postgres-only): id, agent id, caller user id, channel
  (`browser|phone`), Twilio call SID, state (`ringing|connected|ended|failed|rejected`),
  end reason, artifact version and hash, config snapshot, started/connected/ended
  timestamps, provider usage (tokens by kind as reported by Gemini), estimated and
  reconciled cost, Twilio minutes, chat session id, and a lease (owner process, fencing
  token, expiry) renewed every 10 s.
- `voice_call_transcript_chunks` (Postgres-only): call id, sequence, speaker, text,
  interrupted flag. Chunks are written during the call, so a crash keeps what was said.
- State changes are published with `publish_notification` to the caller only (it
  crosses processes through the existing coordination channel).
  `GET /api/v1/voice/calls/current` returns the caller's active call so a refreshed
  page restores presence of a phone call. A browser call has no reattachment: when its
  WebSocket closes, the call ends with reason `client_disconnected`.
- "Picked up" is shown only after Gemini has accepted the session; the ring plays
  locally while the session opens, so the ring also covers the connect time.
- End of call: one finalizer, `finalize_call(call_id, terminal_state, reason)`, used
  by the gateway, the Twilio status callback and the sweeper alike. In one transaction
  guarded by "state is not terminal" it sets the terminal state, releases the
  concurrency slot and minute reservation, records consumed minutes, creates the
  caller's chat session from the transcript chunks, and enqueues a worker job. A
  second caller of the finalizer for the same call does nothing.
- The worker job, retryable and idempotent by call id, writes the summary (one cheap
  LLM call through the broker) and reconciles the cost into the `llm_calls` ledger.
- A sweeper finds rows whose lease expired, calls `finalize_call(..., 'failed',
  'gateway_lost')`, and separately hangs up the Twilio call if still live; that
  hang-up is retried on its own until Twilio confirms.
- Turning voice off for an agent or the instance stops new calls; running calls finish
  under the config snapshot they started with.

### 4.5 Limits and cost

- Per instance: maximum concurrent calls (default 20). Per agent: maximum concurrent
  calls (default 10), maximum call length (default 20 min, spoken warning at 18) and a
  monthly voice-minute cap (default 600). Per user: one call at a time and a daily
  minute cap (default 60).
- Admission, in one transaction: reserves a concurrency slot and a minute allowance
  for the call equal to the smallest of the maximum call length and what remains of
  each minute cap after consumed minutes and the allowances of calls still running.
  An allowance under two minutes is refused: the caller hears or sees "the line is
  busy, try later". The call ends politely when its own allowance runs out; the
  two-minute warning is spoken when the allowance allows it. At finalization the
  unused part of the allowance is released.
- Voice spend is limited in minutes, not tokens, because the agent's token budget is a
  Claude text budget. Cost is estimated from Gemini's reported token usage and the
  pinned model's price during the call, and reconciled after it.

### 4.6 Phone numbers of users

- `user_phone_numbers` (Postgres-only): user id, E.164 number (unique), verified at.
  Holds only verified numbers.
- `phone_enrolment_challenges` (Postgres-only): id, user id, E.164 number, code hash,
  expiry, attempt count. Several users may hold a challenge for the same number at
  once; a correct code inserts the `user_phone_numbers` row in the same transaction,
  and the unique constraint decides the winner (the loser is told the number is
  already registered).
- Enrolment: an outbound Twilio call to the claimed number reads a six-digit code;
  the user types it into the page within 10 minutes. Five wrong codes burn it; at most
  three enrolment calls per user per day. An unverified entry expires after 10 minutes
  and never blocks another user.
- Spoofing mitigations that add no friction for the caller: every phone call is
  audited with the calling number; a phone call's chat session is labelled "phone
  call from +420 … (identified by caller ID)"; the user sees their recent phone calls
  in the profile and can report one they did not make, which deletes its session;
  calls whose Twilio caller-ID verification result is marked as failed, where Twilio
  provides one, are rejected.
- A user can remove a number. A deactivated user's numbers stop working at once.
- REST `GET/POST/DELETE /api/me/phone-numbers`, `POST /api/me/phone-numbers/{id}/verify`,
  and the profile page. CLI and MCP are out of this
  release and classified as exempt in the API-coverage list.

### 4.7 Configuration and secrets

- `instance.yaml` section `voice`: `enabled`, `provider` (`gemini`), `model`,
  `api_version`, limits from 4.5, default voice. Editable in `/admin/server-config`.
- Vault rows `voice/gemini_api_key`, `voice/twilio_account_sid`,
  `voice/twilio_auth_token`, set through a write-only admin endpoint with presence-only
  read, audited with `log_safe`.
- Per agent (Postgres-only `agent_voice_settings`): enabled, voice name, language hint,
  assigned Twilio number (unique across agents).
- Everything is read when a call starts; no restart.
- A switch `voice_calls` in `app/switches.py`, default off.
- The provider sits behind a small `VoiceProvider` interface with one implementation,
  `GeminiLiveProvider`; tests use a fake implementation.
- On-prem: the feature is off until an admin sets the provider and credentials. With
  `voice.enabled` and no key, the Call button is hidden and the API answers a typed
  `voice_not_configured` error. `docs/on-prem-deployment.md` lists Google Gemini Live
  and Twilio in *Appendix A — What leaves your network* (audio, transcript, the
  instruction text) with their processing location and retention terms, and the
  feature in *Appendix B* when not configured.

## 5. Scope

In: artifact as instructions (text and voice), browser call, one Twilio number per
agent, phone enrolment by outbound call, caller-ID identification, caller-only presence, transcript and
summary into chat, limits and cost, admin configuration, a user documentation page in
`app/user_docs/` for calling an agent and registering a phone, `GLOSSARY.md` entries
(*Voice call*, *Instruction artifact*), a changelog fragment.

Out: data tools in voice, outbound calls by the agent other than enrolment, calls from
people outside the company, IVR or one shared number for many agents, audio recording,
voice cloning, a second voice provider, customer PBX/SIP trunk, phone-number CLI and
MCP commands, a React rewrite of the agent page.

## 6. Error handling

| Situation | What the caller gets |
|---|---|
| Unregistered phone number | Spoken message how to register, call ends; row `rejected` |
| No read access to the instruction artifact | Refused without naming the artifact |
| Limit reached | "The line is busy, try again in a few minutes" |
| Gemini fails to connect within 5 s | Browser: error with retry; phone: apology, call ends; row `failed` |
| Gemini drops mid-call | One resume with the resumption handle, else apology and end |
| Gateway process dies | Lease expires, sweeper closes the row `failed`, hangs up at Twilio, partial transcript kept |
| Twilio signature invalid (webhook or stream) | 403, nothing created |
| Maximum length or minute cap reached | Spoken warning two minutes before, then a polite goodbye |

## 7. Testing

- Unit: codec and resampler against fixtures (level, spectrum, no clicks at frame
  boundaries), state machine and fencing, idempotent end-of-call steps, limit
  reservation under concurrency, enrolment attempts and expiry, artifact
  snapshot, size limit and access rule.
- API: Twilio webhook and stream handshake with valid and forged signatures, retried
  webhooks, unregistered and registered callers, browser WS auth and Origin, every
  route's RBAC and audit posture, typed 501 on the DuckDB backend,
  `voice_not_configured` without credentials, current-call endpoint.
- Gateway: a fake `VoiceProvider` drives full calls, barge-in, `goAway` resumption
  without a second greeting, and crash recovery by the sweeper. One opt-in live test
  against Gemini Live gated by a credential.
- Manual acceptance before release, on real phone audio: Czech and English, names and
  numbers, speakerphone noise, interruptions, "would the CEO approve this?", ten
  parallel calls with latency p95 per channel recorded in the PR.

## 8. Before building

- Buy the Twilio +420 number now; check inventory and the account's regulatory bundle
  (Czech local numbers need an address in the number's area and company documents).
  Approval time is account-specific. If the number is not approved at release, the
  release goes out with a temporary foreign number as an explicit product exception,
  replaced later by configuration only.
- Confirm Gemini Live's processing location and retention terms for the paid tier.
- Verify on the devel instance that the ingress keeps a WebSocket open for 20 minutes.

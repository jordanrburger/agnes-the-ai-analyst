# Agent switchboard, extensions and phone PIN — phase 1

Status: approved by product, 2026-10-08. Reviewed by a second model before
implementation. Extends
[`2026-10-08-agent-voice-calls-design.md`](2026-10-08-agent-voice-calls-design.md).

## 1. Goal

Today every agent that takes phone calls needs its own Twilio number. Phase 1
adds one shared **Switchboard** number: the caller dials it, types the agent's
four-digit **Agent Extension**, and is connected exactly as if they had dialled
the agent's own number. A contact saved as `<switchboard>,,<extension>` dials
the extension by itself, so calling an agent stays one tap.

Some agents are sensitive enough that caller ID alone (decision D8 of the
voice design) is not enough. Their owner marks them **locked**; a phone call
to a locked agent then also asks for the caller's personal **Phone PIN**.

## 2. Decisions

| # | Decision |
|---|---|
| S1 | The switchboard is `voice.switchboard_number` (E.164) in the `voice` section of `instance.yaml`, editable in `/admin/server-config`, read on every call. Empty means no switchboard. |
| S2 | The switchboard uses the same Twilio webhook URL as an agent's own number (`/api/voice/twilio/incoming`). The handler tells the two apart by the dialled number. |
| S3 | Every agent gets a permanent extension `1000`–`9999` the first time voice is turned on for it. An extension is unique per instance, is allocated in one transaction (random pick, retry on collision), and is never reassigned: the row outlives the agent's deletion and the voice switch. When all 9000 are used, turning voice on fails with `409 agent_extensions_exhausted`. Agents that already take calls get one in the migration. |
| S4 | The caller is identified by caller ID before anything else. An unregistered number or a failed caller-ID attestation hears the existing message and the call ends. |
| S5 | The extension is read with a DTMF-only `<Gather numDigits="4" timeout="7">` that plays nothing first, so digits a contact auto-dials are not talked over. Silence gets one spoken prompt ("Zadejte prosím čtyřmístný kód agenta." / "Please enter the agent's four-digit code.") and one more Gather; silence again ends the call. The language comes from `call_language(...)`. |
| S6 | An unknown extension, an agent with voice off, a deleted agent, and an agent the caller may not run all hear the same "not found" sentence and count as a wrong code, so the switchboard does not reveal which extensions exist. |
| S7 | Limits: 3 wrong codes per call, 10 per caller number per rolling hour, 200 per instance per rolling hour, and 120 seconds from the first switchboard answer to a connected call. Past any of them the call ends. |
| S8 | Routing state is bound to the Twilio CallSid: every wrong attempt is a row keyed by `(call_sid, kind, seq)`, so a Twilio retry of the same callback is counted once. Every Gather callback is a signed Twilio request, validated exactly like the incoming webhook. After a valid extension the call goes through the unchanged admission gate (`admit_call`) and `<Connect><Stream>`; admission stays idempotent per CallSid through the existing dedupe. |
| S9 | An agent's owner or an admin sets `require_pin` in the agent's voice settings (API, CLI, agent page). |
| S10 | Each user may set one personal Phone PIN of 4–6 digits on `/me/profile`, stored as an argon2id hash. Set, change and remove are session-only routes (a personal access token cannot change it), like phone-number enrolment. |
| S11 | A phone call to a locked agent, through the switchboard or the agent's own number, asks for the PIN after routing and before connecting: a `<Gather input="dtmf" timeout="7">` with no prompt first (so `<switchboard>,,<ext>,,<pin>#` saved in a contact works), then "Zadejte svůj osobní PIN a mřížku." / "Enter your personal PIN followed by the hash key." |
| S12 | Three wrong PINs end the call and are recorded as a rejected call with reason `pin_failed`. Ten wrong PINs within 24 hours lock the user's phone access to every locked agent until they set a new PIN in their profile. A user without a PIN hears that the agent needs a PIN set in their profile. |
| S13 | Browser calls to a locked agent ask for no PIN: the browser session already authenticates the caller. |

## 3. Data (Postgres-only, Alembic `0238_agent_switchboard`)

- `agent_voice_extensions(extension PK 1000–9999, agent_id UNIQUE, assigned_at)`
  — never deleted; the row is the tombstone of a deleted agent.
- `agent_voice_settings.require_pin boolean default false`.
- `user_phone_pins(user_id PK, pin_hash, updated_at, locked_at)`.
- `voice_dtmf_failures(call_sid, kind, seq, caller_number, user_id, agent_id, created_at)`
  — PK `(call_sid, kind, seq)`; `kind` is `extension` or `pin`.

On the DuckDB app-state backend every new route answers the typed
`501 requires_postgres_backend`.

## 4. Call flow

```
incoming (To = switchboard)
  caller ID check ── fail ──> existing message, hang up
  Gather(4 digits, prompt inside, DTMF barges in) ──> /api/voice/twilio/extension
      empty, not prompted ──> Gather with prompt
      empty, prompted      ──> goodbye
      not found            ──> "not found" + Gather with prompt, until a limit
      agent found          ──> locked? ──> Gather(PIN, prompt inside, DTMF barges in) ──> /api/voice/twilio/pin
                               └── no ──> admit_call ──> <Connect><Stream>
incoming (To = agent number)
  as today; a locked agent the caller may run goes through the PIN step first
/api/voice/twilio/pin
  right PIN ──> admit_call ──> <Connect><Stream>
  wrong     ──> prompt again, 3rd ends the call, 10th in 24 h locks the PIN
```

The action URLs carry the routing start time, the Gather sequence number and,
for the PIN step, the routed agent. Twilio signs the full URL it calls back, so
these values cannot be altered by anyone without the account's auth token.

## 5. Surfaces

| Surface | Change |
|---|---|
| `GET/PUT /api/v1/agents/{id}/voice-settings` | adds `extension`, `switchboard_number`, `dial_string`, `require_pin` |
| `agnes agent voice-settings` | shows the extension and dial string; `--require-pin/--no-require-pin` |
| Agent page, Voice calls | extension, copyable dial string, *Add to contacts* (vCard), the lock switch |
| `GET/PUT/DELETE /api/me/phone-pin` | Phone PIN status / set or change / remove (PUT and DELETE session-only) |
| `/me/profile`, Phone numbers | Phone PIN set, change, remove; shows when it is locked |
| `POST /api/voice/twilio/extension`, `POST /api/voice/twilio/pin` | signed Twilio Gather callbacks |

Audit: `voice.twilio.extension`, `voice.twilio.pin`, `phone.pin.set`,
`phone.pin.clear`, `phone.pin.read`, `phone.pin.locked`.

## 6. Out of scope

Showing the extension to people who may call an agent but do not own it, a
spoken directory, PIN for browser calls, and a per-instance setting for the
limits in S7.

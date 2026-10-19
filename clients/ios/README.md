# Agnes for iPhone

A native SwiftUI app for talking to Agnes agents from an iPhone: sign in to an
instance, see the agents with unread marks, open an agent's main conversation
or a topic, start a topic, send a message, watch the answer stream in with
tool steps folded, answer approval and question cards inline, and stop a
running answer. Nothing else: the Library, artifacts, channels, the inbox and
settings beyond the instance and sign-out stay on the web.

iPhone first, iOS 17 or later, light and dark, Dynamic Type and VoiceOver
labels, in the Agnes paper look (`AgnesPalette` from `AgnesCore`).

The user-facing guide is `app/user_docs/iphone-app.md`, served by every
instance at `/documentation/iphone-app`.

## Build

Requirements: Xcode 16 or later and [XcodeGen](https://github.com/yonaskolb/XcodeGen)
**2.46.0** (the version CI installs, pinned by checksum in
`.github/workflows/ios-app.yml`; `project.yml` refuses older versions).

```bash
brew install xcodegen
cd clients/ios
xcodegen generate
open AgnesPhone.xcodeproj
```

`AgnesPhone.xcodeproj` is generated and gitignored: change `project.yml`, never
the project, and run `xcodegen generate` again after pulling.

Command-line build and tests, unsigned, on a simulator:

```bash
xcrun simctl list devices available | grep iPhone
xcodebuild -project AgnesPhone.xcodeproj -scheme AgnesPhone \
  -destination 'platform=iOS Simulator,name=iPhone 16' \
  CODE_SIGNING_ALLOWED=NO build test
```

If `xcodebuild` says *CoreSimulator is out of date*, the Mac's simulator
runtime is older than the installed Xcode: run `sudo xcodebuild -runFirstLaunch`
(or open Xcode once and install the components it offers), then retry.

## Run on a device

1. Open `AgnesPhone.xcodeproj`, select the **AgnesPhone** target, then
   **Signing & Capabilities**.
2. Keep **Automatically manage signing** on and choose the Keboola team. The
   team is deliberately empty in `project.yml`; Xcode stores your choice in
   the generated project, so pick it again after `xcodegen generate`.
3. The bundle id is `com.keboola.agnes.ios`. A personal team cannot register
   that id; for a quick personal build, change `PRODUCT_BUNDLE_IDENTIFIER`
   locally and do not commit it.
4. Connect the iPhone (Developer Mode on), select it as the run destination
   and press Run.

The URL scheme `com.keboola.agnes.ios` is registered in `App/Info.plist`; the
server's sign-in redirect for `redirect=ios` depends on that exact value.

## Architecture

```
App/
  Info.plist, Assets.xcassets      display name "Agnes", URL scheme, app icon
  Sources/
    AgnesPhoneApp.swift             entry point, RootView (signed out / signed in)
    AppModel.swift                  session state, sign-in, sign-out, 401 handling, navigation path
    Auth/
      SignInCallback.swift          PKCE, the sign-in attempt, typed-instance and callback validation
      WebSignIn.swift               ASWebAuthenticationSession wrapper
      SessionKeychain.swift         the session in the Keychain (this device only)
    API/
      AgnesAPI.swift                REST client (URLSession, async/await, bearer token)
      APIError.swift                typed errors and their normalization
    Live/
      ChatFrameAdapter.swift        WebSocket chat frames -> AgnesCore AGUIEvent + transport signals
      ChatSocket.swift              URLSessionWebSocketTask wrapper
      ConversationModel.swift       one conversation: history, socket, recovery, composer, cards
    Views/                          SwiftUI screens, the compact Markdown renderer, cards, palette
Tests/                              AgnesPhoneTests
```

The transport-independent chat code is shared with the macOS app through the
`AgnesCore` library in `clients/macos/Package.swift`: `InstanceOrigin`,
`TranscriptReducer`, `TranscriptItem(historyMessage:)`, `ToolSteps`,
`InteractiveCardDecoder`, `AgentConversationRow`/`AgentThreadRow`,
`AgentMarkdownParser`, `Vocabulary` and `AgnesPalette`. The macOS
`AgentMarkdownView` is AppKit-flavoured and not shared; the app renders
`AgentMarkdownParser` blocks with its own small SwiftUI renderer.

`AppModel` is the one place where a session starts (`signIn`) and ends
(`signOut`, `expire`), and navigation is a value path of `AgentRoute`
(agent slug, name, optional topic id) with `AppModel.open(_:)` to jump to one.
Push notifications, a later step, hook in there: register for remote
notifications when a session starts, unregister on sign-out, and turn a tapped
notification into an `AgentRoute`.

### Sign-in

1. The typed instance goes through `InstanceOrigin.parseTyped`; anything but
   `https` is refused, loopback included.
2. `ASWebAuthenticationSession` (not ephemeral) opens
   `{origin}/cli/auth/start?redirect=ios&state=<random>&code_challenge=<S256>&code_challenge_method=S256`
   with the callback scheme `com.keboola.agnes.ios`.
3. The callback `com.keboola.agnes.ios:/auth/callback?code&state&iss` must
   carry exactly one of each, `state` equal to the active attempt and `iss`
   canonically equal to the chosen origin.
4. `POST {origin}/cli/auth/exchange {code, code_verifier, name: "Agnes iPhone"}`,
   always against the origin chosen before the browser opened, returns
   `{token, email, expires_at, token_id}`, stored in the Keychain with
   `kSecAttrAccessibleWhenUnlockedThisDeviceOnly`.
5. Sign-out tries `DELETE {origin}/auth/tokens/{token_id}`, always wipes the
   Keychain and says so when the server did not confirm the revocation. A `401`
   from any call signs the app out and offers to sign in again.

### Live conversation

Foreground only: the socket closes when the app goes to the background and
the conversation is reloaded and reattached when it comes back. Reconnects
back off at 1, 2, 5 and 10 seconds; after four failures the banner says
*Offline* and retries continue every 10 seconds.

Recovery is history-first, as in the web client: reload the newest history
page and drop transient card state, connect with `last_seq=0`, accept the
replayed cards and the in-progress turn buffer, and reconcile history again on
the first idle `ready`. A message stays pending until its `user_message_ack`;
if the socket drops first, the text goes back into the composer with a notice
and is never resent automatically. Each history request carries a revision and
only the response to the latest one is applied, so a slow, older answer cannot
overwrite a newer one; a *Load earlier* page is dropped when history was
reloaded or the socket recovered while it was on its way. A receive failure on
the socket counts as a close and starts the reconnect. A card answer stays *sending* until its
resolution frame or an error arrives; an uncertain answer is never retried.

## Server contract

The app tolerates unknown fields and unknown frame types. It depends on this
subset.

REST (bearer personal access token, JSON):

| Call | Used for |
|---|---|
| `GET /api/v1/agents?runnable=true&view=picker` | the agent list (`data[]`: `id`, `slug`, `name`, `role`, `initials`, `is_default`, `mine`) |
| `GET /api/v1/agent-conversations` | unread marks and the personal agent (bare list, decoded by `AgentConversationRow`) |
| `POST /api/v1/agents/{slug}/conversation` | get or create the main conversation (`session_id`) |
| `GET /api/v1/agents/{slug}/threads?limit=200&cursor=…` | the topic picker (`data[]`, decoded by `AgentThreadRow`), following `next_cursor` for up to 10 pages |
| `POST /api/v1/agents/{slug}/topics {title}` | a new topic (`409 topic_limit_reached`) |
| `POST /api/v1/agents/{slug}/conversation/read {seq}`, `POST /api/v1/agent-threads/{id}/read {seq}` | read marks, with the newest page's `agent_post_seq`, sent only while the conversation is on screen, the app is active and the newest message has been rendered |
| `GET /api/chat/sessions/{id}/messages?direction=backward&limit=50&cursor=…` | history (`messages[]` with `parts`, `next_cursor`, `agent_post_seq`); `parts` rebuild each assistant turn in the order it happened, prose and tool steps with their results; rows without `parts` show the steps before the answer; an interrupted or cancelled row (an `interrupted` or `cancelled` entry in `tool_calls`) ends with its stored notice, or the app's own interrupted or Stopped wording when `content` only repeats the streamed text; a `turn_paused` row shows its `content` as the partial answer and the server's paused wording (the same text the live `turn_paused` error carries) |
| `POST /api/chat/sessions/{id}/ticket` | a single-use, 60-second WebSocket ticket (`ws_url`, `turn_in_flight`) for every connection attempt |
| `POST /cli/auth/exchange`, `DELETE /auth/tokens/{id}` | sign-in and sign-out |

Errors are normalized from `detail.code`, `detail.kind`, a top-level `error`
or a string `detail`:

| Response | App behaviour |
|---|---|
| `401` | signed out, offer to sign in again |
| `403 agent_profiles_disabled` | "Agents are off on this instance"; stays signed in |
| `409 agent_conversations_disabled` | explained |
| `409 agent_topics_disabled` | topics hidden; the main conversation still works |
| `501 requires_postgres_backend` | explained |
| `403 chat_access_denied` | an access problem, not a sign-out |
| `503 chat_disabled` | chat unavailable |
| `429` | shown, with `Retry-After` when present |

WebSocket (`wss`): the `ws_url` from the ticket is resolved against the origin
and refused unless it keeps the origin's host and port, has no user or
password, a path under `/api/chat/sessions/` and exactly one query parameter,
`ticket`:

| Client frame | Meaning |
|---|---|
| `{"type":"user_msg","text":…,"client_msg_id":<uuid>}` | send a message |
| `{"type":"cancel"}` | Stop |
| `{"type":"approval_decision","request_id":…,"decision":"allow"\|"allow_session"\|"deny"}` | answer an approval card |
| `{"type":"question_answer","request_id":…,"answers":{…}}` or `{…,"dismissed":true}` | answer or dismiss a question card |
| `{"type":"ping"}` | every 20 seconds |

| Server frame | Handling |
|---|---|
| `ready`, `runner_ready` (`turn_in_flight`) | attached; corrects the working state; not a new turn |
| `token` (`text`) | streamed answer text |
| `assistant_message` (`content`) | the final answer text |
| `tool_call` (`tool`, `args`), `tool_result` (`result`) | folded under *Steps* |
| `approval_request`, `question_request` | a card, deduplicated by `request_id` |
| `approval_resolved`, `question_resolved` | settles the card, deduplicated by `request_id` |
| `question_answer_refused` | the card accepts an answer again, with a notice |
| `done` | the turn ended |
| `cancelled` | a *Stopped* notice under the transcript; `done` follows |
| `error` | a turn error (shown under the transcript until the next send, so history reconciliation does not wipe it), a card delivery failure (`request_id` + `card_state`), or the answer to a submit (`client_msg_id`, or `persisted: false`): `persisted: true` keeps the message with a notice and never offers it for resend, `persisted: false` puts the text back in the composer |
| `user_message_ack`, `user_message_nack` | the answer to a submit, matched by `client_msg_id` |
| `turn_state`, `full_refresh` | reconcile history when idle |
| `pong`, `cancel_result` | transport state only |

Frames with a numeric `seq` at or below the last one seen are dropped, except
card frames; frames without `seq` (the answers to a submit) do not move the
cursor. Close code `4401` (or a refused handshake) means a bad or expired
ticket: the next attempt mints a new one. `4404` means the conversation is
gone.

## Tests

`AgnesPhoneTests` covers the sign-in callback validation, the frame adapter,
the error normalization, the WebSocket URL check, tool results restored from
history, and the conversation behaviours that were bugs: a saved-but-undelivered
message, a turn error surviving history reconciliation, a superseded history
response, a late earlier page, a failed socket receive, and read marks sent
before the conversation was on screen. Everything else is verified by running the app.

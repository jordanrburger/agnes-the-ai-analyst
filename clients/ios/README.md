# Agnes for iPhone

A native SwiftUI app for talking to Agnes agents from an iPhone: sign in to an
instance, see the agents with unread marks, open an agent's main conversation
or a topic, start a topic, send a message, watch the answer stream in with
tool steps folded, answer approval and question cards inline, and stop a
running answer. Two read-only tabs sit beside **Agents**: **Artifacts** lists,
searches and reads artifacts in the app, and **Apps** lists apps and opens them
in Safari. A **More** tab links to the rest of the instance in Safari.
Nothing else: the Library, editing and sharing, channels, the inbox and
settings beyond the instance and sign-out stay on the web.

iPhone first, iOS 17 or later, light and dark, Dynamic Type and VoiceOver
labels, in the Agnes design system's colour roles (`AgnesPalette` from `AgnesCore`;
views use only its roles through `Paper`, never a literal colour) and the
system font.

The user-facing guide is `app/user_docs/iphone-app.md`, served by every
instance at `/documentation/iphone-app`.

## Build

Requirements: Xcode 16 or later (Xcode 26 or later to upload to TestFlight) and [XcodeGen](https://github.com/yonaskolb/XcodeGen)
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
      LibraryModels.swift           artifact, Page and app rows, decoded tolerantly
    Library/
      ArtifactReading.swift         embed URL, reader-host check, search snippet runs, relative times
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

The signed-in screen is `MainTabView`: one `NavigationStack` per tab. On
sign-in it asks `GET /api/artifacts?limit=1` and `GET /api/data-apps?view=mine`
once; a tab whose answer is `404`, or `403` with a code containing
`disabled`, is hidden, any other answer shows it (and the tab shows its own
error). A fourth tab, **More**, is always shown: the account, **Open Agnes
in Safari** and rows that open instance pages (Settings, Inbox, Library,
Knowledge, Workflows, Channels, Documentation, What's new) in Safari, each
path resolved against the origin and `https` only, and **Sign out**.

`AppModel` is the one place where a session starts (`signIn`) and ends
(`signOut`, `expire`), a login revision lets a finished sign-out tell itself
apart from a newer sign-in, and navigation is a value path of `AgentRoute` (agent slug and
name).

The app has no push notifications: it requests no `aps-environment`
entitlement and registers no device with the server, so a build needs only
signing.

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
| `GET /api/artifacts?view=all\|mine\|shared&include_trashed=false&limit=50&offset=…&sort=updated` or `&q=…&sort=relevance` | the Artifacts tab (`data[]`: `id`, `title`, `owner_name`, `effective_updated_at`/`updated_at`, `cover_url`, `is_space`, `search_snippet`, `best_section`; `total`), paged by `offset` |
| `GET /api/artifacts/{id}`, `GET /api/artifacts/{id}/pages` | `head_version` and the reader `url`; the Pages (`kind != home`, their `head_version` and `reader_url`); a failing Pages call means no Pages |
| `POST /api/artifacts/{id}/embed-codes {versions:[n], purpose:"view", page_id?}` | a one-time code (`codes["n"]`, 120 s); `409 artifact_viewer_disabled` or `422` retries with `purpose:"embed"`. The web view loads `{url}/v/{n}/embed?c=…` (`&view=1` for a view code) or `{url}/pages/{page}/v/{n}/embed?c=…`, top level, in a non-persistent data store with no script bridge; only the reader host stays in it, a link to another artifact opens it in the app, any other link opens in Safari. Try again mints a new code |
| `GET /api/artifacts/by-share/{share_id}`, `GET /api/artifacts/by-code/{words}`, then `GET /api/artifacts/{id}`, `GET /api/artifacts/{id}/pages`, `GET /api/artifacts/{id}/versions/{n}` or `GET /api/artifacts/{id}/pages/{page}/versions`, `GET /api/artifacts/{id}/space-index?limit=1` | a tapped artifact link (in an agent's answer, a card, or inside an artifact) is resolved and checked before the app pushes its reader onto the current tab, so the reader is pushed only when it can load. Shapes: `https://<any host>/p/{share}[/pages/{page}][/v/{n}][#fragment]` by share id (inside an artifact only on the reader host or the instance), `https://<instance>/a/{words}` by its words, `https://<instance>/artifacts/open?share=…` by share id and `https://<instance>/artifacts/{id}[?page=…][&version=…\|&page_version=…]` by id. A share id or words lookup is always followed by the detail call, because `by-code` also answers a public-link holder whom the detail refuses. The Page, the fragment and the version carry over: the Page must be in the Pages list, a version must be live (`state == "live"` on the home document's `versions/{n}`, a Page's versions list, which lists only live versions), and the embed code is minted for that exact version. A Home Page link to a Space whose `home_mode` is `index` (the generated member list, served only at `/p/{share}`, with no embed route) opens in Safari; only `404 artifact_knowledge_spaces_disabled`, `404 artifact_space_reader_disabled` or `404 not_found` "no such Space" from `space-index` means an ordinary home, any other refusal opens the link in Safari. The same Space opened from the Artifacts tab shows Open in Safari. A missing artifact, Page or version, or any other failure, opens the original link in Safari, `401` signs out; a result that arrives after Back, a newer tap or sign-out is dropped. A user-activated link to another artifact inside the artifact's frame opens the reader the same way instead of loading in the frame. Other `/p/{share}/…` routes (`/versions`, `/review`, `/raw`) and a readable link of another instance stay in Safari. Back to a reader lower in the stack keeps its loaded document and reading position; only Try again, a Page switch or a link to another version or section reloads it. A link inside the artifact to its own Page or version sets the pinned version from the link, and a link without one shows the latest; a named version (or a Page missing from the loaded list) is checked first the same way (Pages list, live version), and a failed check keeps the current document and opens the link in Safari; a link to its own Home Page while `home_mode` is `index` opens Safari directly, while the reader that starts on such a Space (Artifacts tab, Home Page from the menu) shows Open in Safari. Share and the Safari button use the reader link of what is on screen, with `/v/{n}` when a version is pinned |
| `GET {cover_url}` | covers, requested only when the image is on the instance's own host (with the bearer token); a cover on another host, such as an app subdomain, shows the kind tile |
| embed response status | a main-frame answer outside 2xx is cancelled and shown natively: `401` without `WWW-Authenticate` is the password gate ("Open in Safari"), `401` with it means the code was not accepted (Try again), anything else is the failure state |
| `GET /api/data-apps?view=all\|mine\|shared&q=…` | the Apps tab (bare list: `name`, `effective_description`, `owner_name`, `state_label`, `reachable`, `url`, `kind`, `external_url`, `cover_url`); a reachable app's `url`, resolved against the origin and `https` only, opens in Safari, which does not share the app's sign-in, so Safari may ask the person to sign in to the instance once |
| every REST call and cover | a redirect to another scheme, host or port loses the `Authorization` header; a redirect off `https` is refused (`RedirectGuard`, a per-task delegate, so an injected `URLSession` keeps working) |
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

`AgnesPhoneTests` covers the sign-in callback validation, the embed URL, the
reader-host check and the search snippet parsing, the frame adapter,
the error normalization, the WebSocket URL check, tool results restored from
history, and the conversation behaviours that were bugs: a saved-but-undelivered
message, a turn error surviving history reconciliation, a superseded history
response, a late earlier page, a failed socket receive, and read marks sent
before the conversation was on screen, and sign-out finishing locally while
the server hangs. Everything else is verified by running the app.

## TestFlight

`.github/workflows/ios-testflight.yml` archives the Release configuration and
uploads it to App Store Connect. It runs by hand only (`workflow_dispatch`), on
`main` or a `v*` tag, builds the exact commit it was started on, and never
runs for a pull request.

### One-time setup in App Store Connect and GitHub

1. **App record.** In App Store Connect create the app with the bundle id
   `com.keboola.agnes.ios` (Apps, New App). Its name and SKU are yours to
   choose.
2. **App ID.** In the Apple Developer account, Identifiers, make sure
   `com.keboola.agnes.ios` is an explicit App ID. It needs no extra
   capability.
3. **Team API key.** In App Store Connect, Users and Access, Integrations, App
   Store Connect API, Team Keys: create a key with the **Admin** role (cloud
   signing needs it). Download the `.p8` once; note the key id and the issuer id.
4. **GitHub environment.** In the repository settings create the environment
   `ios-testflight`, restrict deployment to the `main` branch and `v*` tags,
   and add the secrets `IOS_ASC_KEY_P8_BASE64` (`base64 -i AuthKey_XXXX.p8`),
   `IOS_ASC_KEY_ID`, `IOS_ASC_ISSUER_ID` and `IOS_TEAM_ID` (the 10-character
   Apple team id). Add required reviewers if uploads should need approval.

### Run it

Actions, **iOS TestFlight**, **Run workflow**, branch `main` (or a `v*` tag).
Or `gh workflow run ios-testflight.yml --ref main`. The version is the
`pyproject.toml` version; the build number is
`<run id / 1000000>.<run id % 1000000>.<attempt>`, so a re-run is a new build.
The workflow needs a macOS runner with Xcode 26 or later and the iOS 26 SDK
(an Apple requirement for uploads); the app itself still targets iOS 17.

The job is done when the upload is accepted. App Store Connect then processes
the build, which can take several minutes; testers see it only afterwards.

### Testers

- **Internal testers.** Add people with an App Store Connect role to an
  internal group in TestFlight; they get each processed build without review.
- **External testers.** Create an external group with a public link. The first
  build of a version goes through Apple's beta app review. Reviewers need a
  working **demo instance and an account on it** (give the address and a
  sign-in in the review notes); without them the review is rejected because the
  app shows nothing before sign-in.

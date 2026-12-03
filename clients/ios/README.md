# Agnes for iPhone

A native SwiftUI app for talking to Agnes agents from an iPhone: sign in to an
instance, see the agents with unread marks, open an agent's main conversation
or a topic, start a topic, send a message, watch the answer stream in with
tool steps folded, answer approval and question cards inline, and stop a
running answer. The first tab, **Home**, shows up to three Needs you items
(with **Show all** for the full list of work still waiting on the person),
the monitored indicators and today's meetings and issues with a brief per item.
**Team** lists the agents and their conversations, **Artifacts** lists,
searches and reads artifacts in the app, with their comments. **Apps** (apps
opened in Safari) and **More** (links to the rest of the instance) open from
Home's toolbar menu. A floating Ask button starts a new topic with the default
agent. Push notifications tell the person when an agent answers or needs an
approval or an answer. Nothing else: the Library, editing and sharing, channels, the rest of
the inbox and settings beyond the instance, notifications and sign-out stay on
the web.

iPhone first, iOS 17 or later, light and dark, Dynamic Type and VoiceOver
labels, in the Agnes design system's colour roles (`AgnesPalette` from `AgnesCore`;
views use only its roles through `Paper`, never a literal colour) and the
system font.

The user-facing guide is `app/user_docs/iphone-app.md`, served by every
instance at `/documentation/iphone-app`.

## Build

Requirements: Xcode 27.1 or later (the CI image's default is 27.1, and uploads to
TestFlight require it) and [XcodeGen](https://github.com/yonaskolb/XcodeGen)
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

### Push notifications on a device

The app registers for remote notifications and tells the server which Apple
push environment the build belongs to. Two things carry that, set per build
configuration in `project.yml`:

| Configuration | `aps-environment` entitlement | `AGNES_APNS_ENVIRONMENT` (sent as `environment`) |
|---|---|---|
| Debug | `development` (`Entitlements/AgnesPhone.entitlements`) | `sandbox` |
| Release | `production` (`Entitlements/AgnesPhoneRelease.entitlements`) | `production` |

A Release archive is exported for TestFlight or the App Store, where Apple
re-signs it and the profile carries `production`; that is why Release
requests `production`. A Release build **run on your own iPhone from Xcode**
is signed with a development profile instead, which only accepts
`development`. Override both for that run, or push registration and signing
fail:

```bash
xcodebuild -scheme AgnesPhone -configuration Release \
  CODE_SIGN_ENTITLEMENTS=Entitlements/AgnesPhone.entitlements \
  AGNES_APNS_ENVIRONMENT=sandbox …
```

The entitlements files are checked in and referenced by explicit
`CODE_SIGN_ENTITLEMENTS` settings; XcodeGen's `entitlements:` generator is not
used because it rewrites the file on every `xcodegen generate`. The App ID
`com.keboola.agnes.ios` needs the Push Notifications capability (see the
TestFlight checklist below). `Info.plist` declares the `remote-notification`
background mode so a silent retract push can clear a notification. The
simulator does not receive remote notifications; a real APNs delivery can only
be checked on a device.

## Architecture

```
App/
  Info.plist, Assets.xcassets      display name "Agnes", URL scheme, app icon
  Sources/
    AgnesPhoneApp.swift             entry point, RootView (signed out / signed in)
    AppModel.swift                  signed-in servers and the selected one, sign-in, sign-out, 401 handling, tab and navigation path, push routing, badge sum
    Push/
      PushRegistrar.swift           permission flow, per-server token registration with bounded retries, binding-based routing
      PushModels.swift              binding, payload checks, environment, tap routing, retract matching, sign-out sequence
      PushActions.swift             notification categories and actions, the device owner check, reminder timing and content
      ApprovalDecide.swift          Approve/Deny from an AGNES_APPROVAL notification: binding lookup, one bounded REST answer, local notice
      NotificationReconciler.swift  removes delivered card notifications on a retract push and on every foreground
      PushBindingKeychain.swift     one registration binding per server origin
      SystemPushCenter.swift        UserNotifications and UIApplication behind the PushSystem and NotificationTray seams
    NeedsYou/
      NeedsYouModel.swift           the Needs you rows, the badge count, and where a tapped row opens
    Dictation/
      DictationSession.swift        one dictation: language check, asset install, listening, stop reasons, one running at a time
      DictationEngines.swift        SpeechAnalyzer (iOS 26+) and SFSpeechRecognizer routes, on-device first
      DictationAudio.swift          the audio session, taken and given back only by dictation
      DictationInsertion.swift      partial and final text placed after what was typed
      DictationSettings.swift       Czech or English, the per-language consent to Apple's servers
      DictationButton.swift         the microphone in the conversation and Ask composers, the More section
      DictationText.swift           dictation strings
    Home/
      HomeModels.swift              monitored indicators from the monitoring brief or Home pins, findings, the change against the previous value, day feeds and briefs
      HomeModel.swift               the Home sections loaded independently, late answers dropped, shown findings recorded once, the per-item brief
      HomeCache.swift               the last Home on disk per server and account, swept on sign-out, replacement and 401
    Auth/
      SignInCallback.swift          PKCE, the sign-in attempt, typed-instance and callback validation
      WebSignIn.swift               ASWebAuthenticationSession wrapper
      SessionKeychain.swift         one account per server origin in the Keychain (this device only), the one-time move of the old single session
    API/
      AgnesAPI.swift                REST client (URLSession, async/await, bearer token)
      APIError.swift                typed errors and their normalization
      LibraryModels.swift           artifact, Page and app rows, decoded tolerantly
      SessionFiles.swift            authenticated download of a file the agent made, for the share sheet
    Library/
      ArtifactQuery.swift           the views, sorts, filters, facets and the Recently opened rows of the Artifacts tab, Continue and Space order
      ArtifactBrowse.swift          the navigation of the Artifacts tab across a fold, its list and home models
      ArtifactReading.swift         embed URL, reader-host check, search snippet runs, relative times
      UniversalLinks.swift          links tapped in other apps: one held link, its questions, and where it lands
      ReaderLinkGate.swift          whether a link activation in the reader may open something: a recent touch, the touched link, or a confirmation
    Availability/
      ServerWatch.swift             what the gateway answers while a server restarts, one probe per server
      ServerViews.swift             its calm placeholder and slim line at the bottom, and the refresh of the visible screen when it is back
    Comments/
      ArtifactCommentModels.swift   threads, permissions and statuses decoded tolerantly, inert Markdown, link and mention rules
      ArtifactCommentsModel.swift   the comments of one shown Page: list, count, status changes
      CommentComposer.swift         one comment or reply being written: draft, send, the check after an unknown outcome
      CommentDrafts.swift           drafts on disk per server, account, artifact, Page and thread
      CommentOutbox.swift           comments sent without a connection: the one sender, its order, waits, refusals and look-ups
      CommentsPanel.swift           what the comments show and where: the sheet, or the list column of the two-column layout
    Offline/
      OfflinePolicy.swift           the strict decoder of what may be saved, refusals and failures
      OfflineReferences.swift       stripping tokens, the canonical resources a document may download
      OfflineFetcher.swift          the reader-host session without credentials, cookies, cache or redirects
      OfflineCapture.swift          one capture: documents, resources, replay, the policy re-read before the commit
      OfflineComments.swift         the comments of a copy: what is kept of them, and a backend that never sends
      OfflineSpaces.swift           the saved list of a Space and the progress of saving its artifacts
      OfflineStore.swift            files per server and person, manifest written last, purge, sweep, lock rule
      OfflineLibrary.swift          saved copies of the signed-in accounts: save, save what is read, check, remove
      OfflineOpening.swift          the state machine of one open: online, saved, locked, closed
      OfflineFallback.swift         one open of the screen: the 4 s wait, the saved copy, late answers and denials
      OfflineReader.swift           the locked-down reader: scheme handler, layers, link gate, replay
    Live/
      ChatFrameAdapter.swift        WebSocket chat frames -> AgnesCore AGUIEvent + transport signals
      ChatSocket.swift              URLSessionWebSocketTask wrapper
      ConversationModel.swift       one conversation: history, socket, recovery, composer, cards
      AnswerExtras.swift            sources, files, artifact cards and suggestion blanks read from frames and history
    Views/                          SwiftUI screens, cards, palette
      HomeView.swift                the Home tab: Needs you cards with Show all, Monitored indicators, Today and its brief sheet
      AgnesComposer.swift           the floating Ask button, the composer that starts a topic with the default agent, the composer accessory slot
      Chat/                         the answer renderer: Markdown blocks, SVG and diagram figures, charts, code, chips
  Resources/
    pele.global.js                  Pele 1.10.1 (MIT, pele-LICENSE.txt), the Mermaid renderer the web uses
NotificationService/                the notification service extension: applies agnes_badge to the badge store, adds the server label
Shared/                             compiled into the app and the extension: SQLite badge store, push badge parsing
Entitlements/                       aps-environment: development (Debug), production (Release); App Group on the app and the extension
Tests/                              AgnesPhoneTests
```

The transport-independent chat code is shared with the macOS app through the
`AgnesCore` library in `clients/macos/Package.swift`: `InstanceOrigin`,
`TranscriptReducer`, `TranscriptItem(historyMessage:)`, `ToolSteps`,
`InteractiveCardDecoder`, `AgentConversationRow`/`AgentThreadRow`,
`AgentMarkdownParser`, `Vocabulary` and `AgnesPalette`. The macOS
`AgentMarkdownView` is AppKit-flavoured and not shared; the app renders
`AgentMarkdownParser` blocks with its own SwiftUI renderer.

An agent answer goes through the same steps as the web's `AnswerMarkdown`:
`AnswerText.prepared` strips trailer fences, repairs icon tokens, turns a
standalone raw `<svg>` document into an `svg` fence and, while streaming,
holds back an open diagram or trailer fence; `AgentMarkdownParser.parse(_:rich:)`
then adds pictures, images, task lists and nested list and quote blocks
(macOS keeps the plain parse). SVG is reduced by `SvgSanitizer` (SVG elements
only, no scripts, `foreignObject`, styles, animation, event handlers or
non-fragment links, ids scoped) and drawn in a `WKWebView` with JavaScript
off, no base URL and a `default-src 'none'` content security policy. Mermaid
is rendered by the bundled Pele in a bare `JavaScriptCore` context (no DOM,
no network) and its SVG goes through the same sanitizer. Flint charts are
drawn natively with Swift Charts.

The signed-in screen is `MainTabView` with three tabs, Home, Team and
Artifacts: one `NavigationStack` per tab. Home swaps between `HomeView` and the
full `NeedsYouView` (`AppModel.needsYouOpen`), so only the full list marks the
inbox seen; Apps and More are sheets from Home's toolbar menu. `MainTabView` sets
`EnvironmentValues.composerAccessory` to `DictationButton`, so the Ask
composer gets the same microphone as the conversation composer; starting one
`DictationSession` stops any other that is running. In a
regular-width window (the open iPhone Duo, a large iPhone in landscape) Home,
Needs you, Team and Artifacts show their list beside that stack:
`ListDetailView` keeps one `NavigationStack` with the same path and the same
pushed screens in both widths and only moves the list between the stack's root
and its own column, so a fold never recreates an open conversation.
In the Artifacts tab `BrowsePath` holds two paths: `path`, the one stack of both widths, and `list`, the list column's own stack
(Recently opened, Spaces, a Space's list). In the compact width `list` is the leading list part of `path`; in the regular width they change
apart, and a list route inside `path` draws the placeholder, because taking a screen out from under the reader would recreate it (`NavigationStack` keys its screens by
position). A list changed while reading returns when the reader is closed. A Space is one route in both: its screen in `path`, its list in the column (`spaceBeside`).
On iOS 27.1 a fold to the closed iPhone Duo can leave the system side bar without the reader's buttons, so `BarAnchor` sets the bar's items again and shows the bar anew after every width change (at once and 0.4 s later), which leaves the screen alone.
`ColumnsLayout` puts the list first, or below the reader when the hinge is horizontal, without changing the identity of either. `forcedDivision` in the environment stands in for the hinge where there is none.
The list itself is rebuilt in its other place on a
fold: `ListPlace` (one per list, in `PlaceBook`) scrolls it back to its top row, and its search text, filter and
sign-out dialog live on the parent. The comments of an artifact in the detail column are drawn over the list column
(`CommentsColumn`, offered to the detail through the environment only in a regular width): the list stays mounted
underneath, hidden from VoiceOver, so **Done** returns it unchanged. `CommentsPanel` holds the open comment, the filter and
the container; the same `CommentsContent` is the sheet everywhere else. A fold only changes the container, the column waits
until the sheet is gone, and any change of the detail path closes the panel. The column hides its navigation bar and draws its own header:
on the iPhone Duo the bar added last takes over the system side bar, and the artifact's own buttons would disappear. An inspector is not used: it opens on the
trailing side, over the artifact. `NavigationSplitView` is not used: on iOS 27.1 its collapse breaks going back
from a screen pushed inside the detail column. The column split follows the
division the system reserves at the hinge (`reservedRegions(kind: .division)`,
iOS 27.1). The transcript does not use `defaultScrollAnchor(.bottom)` for size changes: on
iOS 27 it moves by the lazy stack's estimated height and can end past the last
message, which shows an empty transcript. `ConversationView.follow` scrolls to the
end instead, without animation, until the reader scrolls away. `TranscriptPlace` remembers where the transcript was and restores it
when the width changes (iOS 18 or later); a drag, a send
or Latest cancels it. Unsent drafts live in `DraftStore`, in memory, per sign-in
and session. Comment drafts live in `CommentDraftStore`, in files protected until the first unlock after a
restart (so a draft is also saved while the phone locks), outside
backups, removed when the comment is posted, on sign-out, when another person signs in to that server, and 30 days
after the last change unless the person pressed Send on it without a connection; an expired sign-in keeps them for the same person. On
sign-in it asks `GET /api/artifacts?limit=1` and `GET /api/data-apps?view=mine`
once; when the answer is `404`, or `403` with a code containing
`disabled`, the Artifacts tab or the Apps entry of Home's menu is hidden, any
other answer shows it (and the screen shows its own error). **Home** is the
first tab and always shown; **More** opens from Home's menu and is always
there: the account, **Open Agnes
in Safari** and rows that open instance pages (Settings, Inbox, Library,
Knowledge, Workflows, Channels, Documentation, What's new) in Safari, each
path resolved against the origin and `https` only, and **Sign out**.

`AppModel` is the one place where an account starts (`signIn`, also from
**Add server** in the profile menu) and ends (`signOut`, `expire`). The app can
be signed in to several servers; an account is a canonical origin, its session
and a credential generation (a UUID, new on every sign-in), stored as one
Keychain item per origin, and the selected origin is remembered across
launches. The old single `session` item and its push binding move into this
layout once, on the first launch of this build, without signing out. Only the
selected account has a UI: switching rebuilds the whole signed-in view tree
(its identity is origin, credential generation and login revision), so view
state, cover caches and sockets of the previous server are dropped, and a login
revision guards every async result of the UI. Background work (push
registration, badge counts, teardown, 401) carries its own account and
credential generation instead: a `401` expires only the account whose token got
it, and nothing of an old credential touches a new sign-in of the same server.
The selected tab is `AppModel.tab` (`.home`, `.team`, `.artifacts`), and the Team tab's navigation is a value
path of `ScreenRoute` (an `AgentRoute`, agent slug, name and optional topic
id, or an `ArtifactRoute`) with
`AppModel.open(_:)` to switch to the Team tab and jump to one. Push
notifications hook in there: one `PushRegistrar` owns the permission and the
device token for the whole app and keeps one registration and binding per
account; a tapped notification is routed by its `registration_id` and
`registration_generation`, which must match an active binding exactly (an
unknown or stale one is ignored without any network call), switches to that
server when needed and becomes an `AgentRoute`. A link to an artifact opens in
the account of its server: the link's origin, or for a `/p/<share>` reader
link the account whose reader origin (`origin` of `GET /api/page-data/artifacts`)
it is on, or else a reader host seen in that account's artifacts for exactly
one account; anything else opens in Safari. Every entry point (links in
answers, artifacts and Needs you) resolves the account first. When the Keychain cannot be read because
the phone is locked (`errSecInteractionNotAllowed`, for instance when a silent
push cold-starts the app), the app waits in a locked phase: it neither signs
out nor clears notifications, and reads the session again at launch, on
foreground and on a tap. The session item keeps
`kSecAttrAccessibleWhenUnlockedThisDeviceOnly`; a retract push does not need
it.

### Universal links

A `https://<reader host>/p/…` link tapped in another app opens here. The reader
host serves `/.well-known/apple-app-site-association` while
`push.apns.team_id` and `push.apns.topic` form a valid app id, whatever the push
switch says; `app/artifacts/app_links.py` lists what stays in the browser
(sub-paths that are not a document, and any URL with `reader`, `utm_*` or an
access query) before it includes `/p/*`. The entitlements name the hosts
explicitly; another instance's host needs its own entitlement and a new build.
Apple caches the file, so a change can take a week to reach a phone; the app
therefore classifies every link again.

`UniversalLinks` holds one link, the newest, with one generation from receipt
to presentation; sign-out, **Not now** and a tapped notification drop it, and it
expires after 10 minutes. It waits while accounts cannot be read, the app is
inactive, a sign-in runs or the notification explainer is up. An account is
matched like any other link; with no match it waits for the saved copies and
asks the servers once for their reader origins, at most 5 seconds. The artifact
already on screen in the same version gets the Page, section or comment and
keeps its reader; otherwise the reader is pushed onto the Team tab. A presented
sheet, an unsent chat message or an open conversation that a server switch would
drop is left only after **Open**. A refusal opens the browser; a failed
connection or a server that is away offers **Try again**. The browser always gets the original URL.
So that Safari's sign-in does not bounce it back, `HandOffs` remembers in memory
for two minutes that the app sent that share to the browser; a universal link
for it then goes straight back, once. Every place that opens a URL outside goes
through it; a sign-in or sign-out clears it. A held link expires also at a
dialog's answer; a cancelled or failed sign-in started from the dialog drops it
and a successful one retries it once. A sign-in that would drop an unsent message
asks first. A discovery that fails is reported as unreachable, never as no
account. The password gate sends the browser to the tapped link while the reader
is on its Page and version. Nothing is stored on disk, and the custom scheme never navigates.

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
   Keychain, calls `unregisterForRemoteNotifications` so APNs stops delivering
   to the old device token even when the server delete fails offline (the
   next sign-in registers again), and says so when the server did not confirm
   the revocation and keeps the retry record described under Push
   notifications, with or without a push registration. Sign-out removes only the selected server; the app then
   shows another signed-in server, or the first sign-in after the last one.
   A `401` from any call expires only the account whose token got it.

### Push notifications

After the first successful sign-in the app shows a short explanation, and only
then asks iOS for permission, and only when the status is *not determined*
(the status is re-read whenever the app becomes active). Refusing leaves chat
fully usable; **Turn on notifications** in the account menu and on More asks
again, or opens the iPhone's Settings once iOS has been told no.

While signed in and allowed, every launch and foreground calls
`registerForRemoteNotifications`; each device token (lowercase hex) is sent with
`PUT /api/v1/me/push-devices {device_token, environment, capabilities, alert_level}`
(`capabilities` is `["structured_v1", "approval_actions_v1"]`; a server that refuses the two new fields
with `400` or `422` gets the plain body at once). `approval_actions_v1` tells the
server this build can answer an approval from the notification, so only such a
phone gets `AGNES_APPROVAL` with `"actions": "decide"`. The registration is sent
again on the first foreground after every launch (the last-registered token and
time are kept in memory only), so an updated build declares the new capability
without a sign-in. `alert_level` is
**Notifications** in the account menu, `everything` or `needs_you`, kept per
server and forgotten on sign-out and when another person signs in; the row shows only when the server's answer
carries `alert_level`, a change registers again, and one that did not get
through is sent on the next foreground. The answer's
`{id, registration_generation}` is stored in the Keychain with the instance
origin, the token id and the environment. `503 push_not_enabled` marks push
unavailable for that instance and login (a new sign-in tries again); other
failures retry a bounded number of times, honoring `Retry-After` on `429`; a
result that arrives after the login changed is dropped. A foreground repeats
the (idempotent) `PUT` for the current login at most once an hour (the server
counts it toward the hourly registration quota), and at once when the device
token or the login changed, unless one is already in flight, so a registration
of a previous account that the server committed late is still overwritten.

Sign-out and 401 of one server first drop its local binding and its badge
count, then, independently, `DELETE /api/v1/me/push-devices/{id}` and revoke
the token (a failed delete never blocks the revocation), then remove only the
delivered notifications issued under that binding (or, when a new sign-in to the
same server got the same registration and generation back, only the older
ones). The old token, and the binding if there is one, are kept in a Keychain
record per origin, registration and token, written before the account is removed; if it
cannot be written, sign-out does not proceed and the app says so. Replacing a
sign-in by signing in again writes the same record for the old token, best
effort. Once the device is removed the retries only revoke the token. The app
retries only on launch, foreground and device-token change (there is no timer
while it stays open), no earlier than the
record's next attempt time (`Retry-After`, otherwise exponential backoff from
30 seconds up to an hour), until the server confirms the revocation, answers it
with 401 or with 404 `Token not found` (the token has no row for this person, so
it is unusable; any other 404 retries), the token expires, or 90 days pass since the
first failed attempt. That binding's delivered notifications are cleared
as soon as the device is removed or the token revoked. Only one retry run is in
flight at a time, it reloads each record before attempting it, and it only
removes its own record. Only the last sign-out calls
`unregisterForRemoteNotifications` and clears every delivered notification and
the badge. A new device token is registered with every signed-in server
independently. Delivered cards are reconciled per server with that server's
API, and a retract push is applied only when its binding is active (while the
Keychain is locked, only the card with the same registration ID, generation,
request and chat is removed). The icon badge is the sum of the latest known new Needs you counts
of all signed-in servers, refreshed on every foreground with bounded
concurrency; the **Home** tab shows the selected server's count, and only
the selected server is marked seen, while its full Needs you list is on screen.

The icon badge also stays current while the app is closed. Every alert push
carries `agnes_badge` (that server's new Needs you count) and
`agnes_badge_as_of` (the database time the count was read, epoch
milliseconds) with `mutable-content: 1`, and the notification service
extension `AgnesNotificationService` (bundle id
`com.keboola.agnes.ios.notification-service`, embedded in the app) applies it
to a small badge store before iOS shows the alert. The store is SQLite in the
App Group container `group.com.keboola.agnes.ios`, shared by the app and the
extension (`Shared/BadgeStore.swift`, compiled into both), with one row per
push binding: registration id, generation, account origin, count, `as_of`
and a tombstone flag; the count stays unknown until the first reading arrives.
No tokens or other secrets go there. Each operation opens its own connection in
WAL mode with a busy timeout, runs in one `BEGIN IMMEDIATE` transaction and
closes, so the app and the extension never lose each other's writes. Every
store call of the app runs inside a background task assertion (ended by its
expiration handler at the latest), so iOS does not
suspend the app in the middle of a transaction while it holds the file lock
(which iOS punishes by terminating it); when the app is already in the
background with less than two seconds left, the call is skipped. A count is
applied only when its `as_of` is newer than the stored one and the binding is
not tombstoned; the icon is the sum over active bindings with a known count.
The extension is network-free. For a known, active binding it applies the
count and sets the notification's badge to the new sum. For an unknown or
tombstoned binding, or a push without the fields (an older server), it does
not apply anything but still sets the badge to the current sum, so a late push
of a signed-out server cannot put its own `aps.badge` on the icon. Apart from a
timeout (below), only when the store cannot be opened or written does the
original content go through and iOS shows that server's `aps.badge`. Once the
computed badge has been published as the fallback, the extension reads the
active rows once more; when the alert's binding is among them and
they span two or more accounts, it adds to the alert's subtitle (`phrase · host`,
or the host alone when there is no phrase) that binding's
account origin formatted like the account switcher (host, plus the port when
it is not the default), taken from the store and never from the payload. With
one account, or for an unknown or tombstoned binding, the subtitle stays as it
arrived. If the extension runs out of time (`serviceExtensionTimeWillExpire`)
before the computed badge has been published as the fallback, the original
content goes through; once it has been published, a timeout delivers the
computed badge and skips only the label. Foreground
alerts are system banners of the same extension-modified content, so they
carry the same label. The app activates a binding in the store
when a push registration succeeds, seeding the count from its latest reading
of that server (with its `as_of`) and tombstoning the older bindings of the
same account; a binding loaded from the Keychain at launch is added if it is
missing but never brought back from a tombstone (only the server confirming the
same registration and generation again, which it does only for the same
person, does that). It tombstones a binding before it removes it locally on
sign-out, expiry or replacement, so a push still in flight cannot bring the
count back. A failed store write is retried once and then logged without
blocking sign-out; at launch and on every foreground the app tombstones every
active row that is not a current binding, which repairs a lost tombstone, and
again reactivates a binding the server confirmed in this run when that write
was skipped or failed. A store call is also skipped when the app is not active
and iOS refuses the background task. The
app applies its foreground counts from `GET /api/notifications/unread-count`
(`needs_you_new`, `needs_you_new_as_of`) through the same rule. Removing a
delivered notification never lowers a count; a retract carries none. An
account without an active push binding (for example on a server with push
off) gets a count-only row keyed by its origin, written only by the app from
its foreground readings with the same `as_of` rule, counted in the store total
the extension shows, tombstoned on sign-out and expiry, and retired in the same
transaction that activates the account's first binding, which takes over its
count and `as_of` unless the app's own reading is newer, so an account is never
counted twice; signing in again to the same server starts the row from an
unknown count. The extension never writes a count-only row. An account whose
row has no count yet adds its in-memory count. The app opens the store lazily,
on its first guarded call, never when it is constructed. When the App Group container is unavailable (for example a
build signed without the entitlement), the app falls back to the in-memory sum
and the extension changes nothing.

A notification is acted on only when its `registration_id` and
`registration_generation` equal the stored binding of the current login. The
payload is a navigation hint, never an authorization: a tap looks the
`session_id` up against the current instance with `GET /api/v1/agent-conversations`
(main conversations and their open topics), switches to the Team tab and
opens the conversation or topic, where its card is. A session missing from that
list (a plain web chat) is checked with `GET /api/chat/sessions/{id}/status`
and opened at `{origin}/chat?session=<id>` in Safari; a `403` or `404` there
shows a quiet message. A banner is suppressed in the foreground only
while that exact session is on screen (`ConversationModel` reports the visible
session, so the topic picker counts); a notification without a conversation
always shows.

A notification without a `session_id` carries a `notification_id`: the app asks
the account of the binding for `GET /api/notifications/{id}` and opens the row
like a row of the Needs you tab, a chat card at its exact request. A row or
conversation that is gone or refused, a row already resolved, or a server without
that call, opens Needs you with a message. `inbox_summary` (no ids) opens Needs you
without a check. The exact request is searched in the loaded and replayed items,
then in up to ten older pages; when it is in none the app says so, and a search cut
short by a slow or lost connection or a failed page starts again on recovery. Once something
opened, the payload's `delivery_id` is reported once with `POST /api/v1/me/push-deliveries/opened`,
and an update is marked read with `POST /api/notifications/{id}/read`, both best
effort. A tap closes any sheet first.

The app registers three categories. `AGNES_UPDATE` has no actions.
`AGNES_NEEDS_YOU` has **Review** (foreground, the same as a tap) and **Remind me
in 5 min** (no foreground); neither decides anything. `AGNES_APPROVAL`, sent only
with `"actions": "decide"` to a phone that declared `approval_actions_v1`, has
**Approve** and **Deny** (background, `.authenticationRequired`, Deny destructive)
and **Review**. Approve and Deny never go through the tap path:
`ApprovalActionHandler` resolves the payload's registration id and generation to
its server and credential, sends one
`POST /api/v1/sessions/{sid}/approvals/{rid}` with `Idempotency-Key: <rid>:<decision>`
bounded to 20 seconds and authorized with that account's own sign-in token,
removes the notification, posts one notice without actions and calls the
completion handler once; the whole handler, notice included, is cut off after 25
seconds. `delivered` posts a quiet **Sent to <agent>**, `409 idempotency_key_reused`
a quiet **Already decided on this phone**; a locked Keychain, an unknown binding, a
401 (which signs out only that account), a network failure or a timeout posts
**Open Agnes to check** without a retry; `already_answered` and `unknown_request`
post their own notice. The phone's clock never decides that a card expired: the
server's answer does. Opening a notification asks for no device check. In the
app, an approval card is one tap when its `approval_request` frame carries
`decidable: true` or a decide push for the same server, account, session and
request arrived in this process (kept in memory until the card resolves); any
other approval runs `deviceOwnerAuthentication` and sends only on `.allowed`
while the card is still pending. A tap waits until the app is
active. A tap that arrives before the app has restored its accounts, or while it
is not active, is kept with its action, binding, generation and sign-in, and is
dropped when that account signs out or its sign-in is replaced; the account is
checked again after the lookup.

**Remind me in 5 min** copies the alert into a local notification for the same
binding and generation: after 5 minutes, or halfway to the payload's `deadline`
when less than 10 minutes remain. With less than 60 seconds left nothing is
scheduled and the notification is put back without a sound, as when scheduling
fails; after the deadline it is dropped. Other copies of the same card are removed,
and a card already retracted is not scheduled. While the Keychain is
locked only a binding the badge store marks as signed out is refused, the rest is
checked on the next foreground. A reminder, waiting or
delivered, is removed by the same rules as the original: a retract, the
foreground check, sign-out, a replaced sign-in or binding. Best effort: a phone
that has not learnt of the resolution still shows it, and iOS may delay it.

A card answered elsewhere, expired or cancelled is cleared best effort. A
silent push (`content-available`) with `agnes_kind` or `kind` `"retract"` and a
`notification_id` removes the notifications of that inbox row whose
`notification_generation` is not newer than its own (absent on either side: any); with `request_id`
and `chat_id` it removes the delivered notifications whose `request_id` matches;
if a notification of that conversation carries no `request_id`, it is removed
when the conversation's turn has ended. On every foreground the app also
checks each conversation that still has a delivered approval or question
notification (up to ten per foreground, the least recently checked first, so
every conversation is reached) with `GET /api/chat/sessions/{id}/status` and removes
them when its `state` is `idle` (a card only waits inside a running turn) or
the conversation answers `404`. A notification of an inbox row is checked the
same way (up to ten rows) with `GET /api/notifications/{id}` and removed when the
row is resolved, read or gone (`404 notification_not_found`; any other `404`
removes nothing). A card that came back during the check stays. iOS may delay or drop silent pushes, so a stale
notification can stay until the next foreground.

### While a server updates

`ServerSignal` reads every answer of the selected account's client and of `offlineRead`, on the server's own origin, except the routes the chat process serves behind a split deployment (`AgnesAPI.isGateway`: `/api/chat/*` and an agent's `conversation`): the health of one process says nothing about the other. A conversation waits for those by itself (`ServerPatience`: the same steps and five minutes, ended only by a connected chat or a loaded conversation), and a return of the rest of the server only makes it try once at once. A `502`, `503` or `504` with
`X-Agnes-Maintenance` or `error: server_upgrading` is *updating*; one whose body is not JSON is *maybe*; any other answer, also a JSON `503` of the app itself, is an answer.
In `APIError` both stay `.server` with the codes `server_upgrading` and `gateway_unavailable` (`isServerAway`), so no rule about `5xx` changes: they are not a `401`, not a
switched-off feature and not a denial, a comment's `POST` is still of unknown outcome, and a saved copy's check is *unavailable*. `ServerWatch` (in `AppModel`, per server origin) keeps the outage and one probe,
`GET /api/health` without the token: after `retry_after` (5 to 30 s), then 1.5 times longer up to 30 s, up to a fifth more at random, only in the foreground, at once when the app comes back, and never after the
account is gone. An answer ends it only if it was asked for after the outage was last seen. `onServerReturn` then reloads the screen on view, hidden ones when they are opened; an open reader reads a failed comments list again, also with the comments closed, and does not reload its document; waiting comments that rest for lack of an answer are taken up again; the Artifacts home's own look for an unreachable server
stands still meanwhile. Covers that failed and topics that could not be read are loaded again. A failure that arrives after the return is tried once more by its placeholder; only failures of these two kinds (and no connection meanwhile) look calm, a denial stays itself. After 300 s in the foreground, whether the probe is answered or not, the text offers **Try again**. A `502`-`504` of the reader host alone shows the calm text with **Try again** and starts no probe.

### Needs you

`GET /api/notifications?section=needs_you&limit=100` (then `&before=<next_cursor>`
when the last row appears, skipping pages that add no waiting row, a refresh
dropping a page in flight) fills the tab in the
server's order (most recent activity first), on appear, on pull to refresh, on
every foreground and when a notification arrives while the app is open. A row
whose `resolved_at` is set or whose `needs_you` is false is left out. Reading a
row changes nothing on the server; it leaves the list only when the work is
handled. The tab badge, the app icon and the per-server counts are
`needs_you_badge` from `GET /api/notifications/unread-count`, or `needs_you_new`
on a server without it. A reading is dropped when its `needs_you_new_as_of` is
older than the known one, or, without it, when its request started earlier than
the applied one, so a slow refresh never brings a count back over a newer zero;
a count read after `POST /api/notifications/seen` is kept even when the person
switched server meanwhile. Only the selected server is marked seen.

The account menu shows each server's count in its title (`host (3)`; a menu does
not render a second line). Other servers with new items are rows at the top of
Needs you, with the number the icon uses; a tap switches to that server. Rows the
number meant have a dot: those that arrived (`created_at`, or `visible_after` when
later) after the last seen time, at most as many as the count, and not the
admin queue roll-ups the number leaves out (`admin_queue` rows whose `target_type`
is `admin_queue` or equals `target_id`; a single queue request has its own id). `POST /api/notifications/seen` still follows
`needs_you_new`, so opening the tab clears the web bell too. The API gives no
seen time, so the app keeps it per server and person, from the count's `as_of`
(the phone's clock without one), also after a visit with nothing new. Without a seen
time, or on a server without `needs_you_badge`, there are no dots. A count of zero
before the person opened the tab (seen elsewhere) removes them. Dots belong to rows on screen when the count was read (a later page adds none) and
stay after the number clears, until the person leaves the tab. The tab takes only
an accepted reading.

A tapped row opens by its `kind` and `url` (resolved against the origin,
`https` only). Only a plain artifact read opens natively: an artifact link opens
the in-app reader on the Needs you tab, through the same resolution as a link
in an answer. Rows the app has no controls for open their `url` in Safari:
`agent_question` (the durable question card, which the native history does not
render), `artifact_access_request`, `artifact_ownership_offer`, any link to an
artifact's `#access-requests` panel, and everything else, workflow approvals
and tasks included. A row without a `url` opens the web Inbox.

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
| `GET /api/artifacts?view=all\|mine\|shared&include_trashed=false&is_space=false&sort=…&limit=…&offset=…`, with `watching=true`, `space`, `owner`, `status`, `tag` (My label), `keyword` (Tag), `has_live_data`; a search sends `q` and no `is_space` | the list of the Artifacts tab, paged by `offset`. `view=instance` is refused to the app, so it is not offered. **Shared with me** keeps a row as the web's `isSentToMe` does (`shared_directly`, or a group other than `everyone`) on the phone: it asks pages of 200, up to five at a time, until 20 rows are there, and shows no total. A hit whose `best_section.page_id` is set opens that Page. `search_mode: degraded` and `partial` show one line |
| `GET /api/artifacts?is_space=true&limit=200`, `GET /api/page-data/artifacts` (`space_reader_enabled`) | **Spaces**: read page by page to the end only when `space_reader_enabled` is `true`; `false` or no flag hides the section, a failed read of it is an error with **Try again**. **All** shows a number only when every page arrived |
| `GET /api/artifacts/facets?…` | the Filters sheet: the same parameters as the list; a value list is asked without its own filter. Counts are left out in **Shared with me** and in a search, where they would not be the shown rows |
| `GET /api/me/recent-artifacts?limit=100&cursor=…` | **Continue** and **Recently opened**, merged with the openings in this session (`OpenedHere`) and the opening dates of saved copies; the server's date wins within a minute; after an answer a local date counts only when it is later than the request or was never reported, and a reported opening the answer should hold but does not is forgotten, so an entry removed on the web stays away (offline every saved copy counts); an entry with only a `reader_url` (a public link) opens it in Safari; an entry that is not `accessible` is hidden. only a `403` or `404` of the server itself means no list, a malformed or oversized answer is a failure that keeps the old entries; the request is the one client of the sync (`recentAnswer`), allowed on any network |
| `POST /api/artifacts/{id}/opened` | once per screen, for a loaded document and for a Space shown as its list |
| `GET /api/artifacts/{id}`, `GET /api/artifacts/{id}/pages` | `head_version` and the reader `url`; the Pages (`kind != home`, their `head_version` and `reader_url`); a failing Pages call means no Pages |
| `POST /api/artifacts/{id}/embed-codes {versions:[n], purpose:"view", page_id?}` | a one-time code (`codes["n"]`, 120 s); `409 artifact_viewer_disabled` or `422` retries with `purpose:"embed"`. The web view loads `{url}/v/{n}/embed?c=…` (`&view=1` for a view code) or `{url}/pages/{page}/v/{n}/embed?c=…`, top level, in a non-persistent data store with no script bridge in the page's own script world (see *Passages in the reader*); only the reader host stays in it, a link to another artifact opens it in the app, any other `https`, `mailto` or `tel` link opens outside (an `http` link does nothing). WebKit reports a script's `a.click()` as `.linkActivated`, so `ReaderLinkGate` also requires a still, single-finger touch that ended in the web view within the last two seconds; one touch authorises one navigation, in any frame, and in-document fragments need none. An activation without a touch opens nothing, except that while VoiceOver, Switch Control or a hardware keyboard is in use, or once after a long press (its **Open** action), the app asks in a native alert naming the destination host; after Cancel it does not ask again until a real tap or long press or a new document load. A tap anywhere in the artifact authorises one Page or artifact link within those two seconds. Before a touched link leaves the app, `TouchedLink` reads, in the isolated `.defaultClient` content world, the `href` of the link under the touch (open shadow roots included); only the same absolute URL opens directly. Anything else (a button, a link in a frame, a moved element, a failed lookup or one over 300 ms) asks in the same alert, at most once per tap. A Page, version or artifact link tapped inside the reader that cannot be opened in the app also asks in that alert before it opens in Safari. Voice Control has no public state to read, so a link it activates without a touch opens nothing. Try again mints a new code |
| `GET /api/artifacts/by-share/{share_id}`, `GET /api/artifacts/by-code/{words}`, then `GET /api/artifacts/{id}`, `GET /api/artifacts/{id}/pages`, `GET /api/artifacts/{id}/versions/{n}` or `GET /api/artifacts/{id}/pages/{page}/versions`, `GET /api/artifacts/{id}/space-index?limit=1` | a tapped artifact link (in an agent's answer, a card, or inside an artifact) is resolved and checked before the app pushes its reader onto the current tab, so the reader is pushed only when it can load. Shapes: `https://<any host>/p/{share}[/pages/{page}][/v/{n}][#fragment]` by share id (inside an artifact only on the reader host or the instance), `https://<instance>/a/{words}` by its words, `https://<instance>/artifacts/open?share=…` by share id and `https://<instance>/artifacts/{id}[?page=…][&version=…\|&page_version=…]` by id. A share id or words lookup is always followed by the detail call, because `by-code` also answers a public-link holder whom the detail refuses. The Page, the fragment and the version carry over: the Page must be in the Pages list, a version must be live (`state == "live"` on the home document's `versions/{n}`, a Page's versions list, which lists only live versions), and the embed code is minted for that exact version. A Home Page link to a Space whose `home_mode` is `index` (the generated member list, served only at `/p/{share}`, with no embed route) pushes the reader with the native Space index in place of the web view; only `404 artifact_knowledge_spaces_disabled`, `404 artifact_space_reader_disabled` or `404 not_found` "no such Space" from `space-index` means an ordinary home, any other refusal opens the link in Safari. The same Space opened from the Artifacts tab shows the same native index. A Page id that is not in the list is asked once at `GET /api/artifacts/{id}/pages/{ref}`, which resolves aliases and the Home Page's ids; the version and the comment are kept. A comment link whose Page does not exist opens the Home Page, and one whose version is gone opens the latest. Any other missing artifact, Page or version, or any other failure, opens the original link in Safari (from inside the reader only after the **Open** alert), `401` signs out; a result that arrives after Back, a newer tap or sign-out is dropped. A user-activated link to another artifact inside the artifact's frame opens the reader the same way instead of loading in the frame. `/p/{share}[/pages/{page}][/v/{n}]/review[#rv-thread-…\|#rv-reply-…]`, `/p/{share}/review?v={n}` and `/artifacts/{id}?comments=1#rv-thread-…` open the reader at that comment, on the Page it is on now, or at the list when it cannot be found; the comment part never reaches the page as a fragment. Other `/p/{share}/…` routes (`/versions`, `/raw`) and a readable link of another instance stay in Safari. Back to a reader lower in the stack keeps its loaded document and reading position; only Try again, a Page switch or a link to another version or section reloads it. A link inside the artifact to its own Page or version sets the pinned version from the link, and a link without one shows the latest; a named version (or a Page missing from the loaded list) is checked first the same way (Pages list, live version), and a failed check keeps the current document and asks before it opens the link in Safari; a link to its own Home Page while `home_mode` is `index`, and Home Page from the menu, show the native index. Share and Open in Safari (**More** menu) use the reader link of what is on screen, with `/v/{n}` when a version is pinned |
| `GET /api/artifacts/{id}/comments?origin=comment&page_id=…`, `GET …/comments/{thread}`, `POST …/comments {body, version, page_id?, selector?, mentions?}`, `POST …/comments/{thread}/replies`, `PATCH …/comments/{thread} {status, addressed_in_version?, note?}`, `GET …/comments/mentionable?q=…&thread=…` | the comments sheet of the shown Page, all statuses in one read, the open count counted locally; `403` or `404` hides the button. A document comment carries the version on screen when composing started, also when a newer one is shown later. `addressed_in_version` is the head read just before the confirmation. `GET /api/artifacts/{id}` is read before a comment is sent by itself (see *Comments that send themselves*). A `POST` whose outcome is unknown (timeout, lost connection, `408`, `5xx`, an unreadable answer) is never repeated by itself: the app reads the list (three times over seven seconds) or the thread and looks for an own comment with the same body, Page and version, or an own reply with the same body (byte for byte: the server stores bodies unchanged), that a read just before the `POST` did not show; **Try again**, and Post after **Edit**, read once more before anything is sent. The attempt must be stored in the draft before the `POST`, else nothing is sent, so the same check runs after the app was killed. A link to a reply that is not on the shown Page is looked up once in `?origin=comment&all_pages=true`. Comment text renders without images, diagrams or charts; links open after a native confirmation, `https` and `mailto` only |
| `GET /api/me` | `account_id`, to recognise an own reply in that check |
| `GET {cover_url}` | covers, requested only when the image is on the instance's own host (with the bearer token); a cover on another host, such as an app subdomain, shows the kind tile |
| `GET /api/artifacts/{id}/space-index?limit=50&offset=…&include_locked=true` | the native Space index shown instead of the web view when the home is `index`: `title`, `groups[{label, items[{id, title, summary, cover_url, updated_at, locked, request_access_url}]}]`, `next_offset`. A section per group label (no header for a `null` label), rows look like Artifacts rows; the item's `cover_url` is on the reader host, so an unlocked item with a cover loads `GET /api/artifacts/{id}/cover?w=480` from the instance through the same cover loader instead, and a locked item has none; paging asks for `next_offset` when the last row appears, a later page continues its group and never repeats an item, and a refresh drops a page still in flight. An unlocked item pushes the reader for its `id` onto the same tab, so Back returns to the index; a locked item shows a lock and opens its `https` `request_access_url` in Safari, never the reader. `401` signs out through the same token check as every screen |
| embed response status | a main-frame answer outside 2xx is cancelled and shown natively: `401` without `WWW-Authenticate` is the password gate ("Open in Safari"), `401` with it means the code was not accepted (Try again), anything else is the failure state |
| `GET /api/data-apps?view=all\|mine\|shared&q=…` | the Apps tab (bare list: `name`, `effective_description`, `owner_name`, `state_label`, `reachable`, `url`, `kind`, `external_url`, `cover_url`); a reachable app's `url`, resolved against the origin and `https` only, opens in Safari, which does not share the app's sign-in, so Safari may ask the person to sign in to the instance once |
| every REST call and cover | a redirect to another scheme, host or port loses the `Authorization` header; a redirect off `https` is refused (`RedirectGuard`, a per-task delegate, so an injected `URLSession` keeps working) |
| `POST /cli/auth/exchange`, `DELETE /auth/tokens/{id}` | sign-in and sign-out |
| `X-Agnes-Client: iphone` on every REST call | which client answered, for measurement only |
| `GET /api/notifications/{id}`, `POST /api/v1/me/push-deliveries/opened {delivery_id}` | the row behind a notification; the tap report. A server without them: Needs you with a message; no report |
| `PUT /api/v1/me/push-devices {device_token, environment, capabilities, alert_level}`, `DELETE /api/v1/me/push-devices/{id}` | push registration (`{id, registration_generation}`); `503 push_not_enabled` when the instance has push off or not set up for that environment |
| `GET /api/chat/sessions/{id}/status` | `state` (`idle` clears the conversation's delivered card notifications) |
| `GET /api/notifications?section=needs_you&limit=100` | the Needs you tab (`items[]`: `id`, `kind`, `title`, `body`, `url`, `reason`, `created_at`, `resolved_at`, `needs_you`) |
| `GET /api/notifications/unread-count` | the badge (`needs_you_badge`, else `needs_you_new`; `needs_you_new_as_of`) |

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
| `503 push_not_enabled` | push marked unavailable for this login; chat unaffected |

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
| `question_answer_refused`, `approval_decision_refused` | the card accepts an answer again, with a notice |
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
the server hangs. `PushRegistrarTests` covers the push behaviours that carry risk:
a notification whose generation, registration or login does not match the stored binding is ignored,
`503 push_not_enabled` marks push unavailable until a new login, a registration result that arrives after
the login changed is discarded, retries are bounded and honor `Retry-After`, sign-out invalidates routing
before any network call and still revokes when the delete fails, authorization is requested only when
not determined, and a tap resolves to a topic. `NotificationReconcilerTests` covers a retract removing only
its own card, foreground reconciliation keeping answers and busy conversations, and where a Needs you row
opens. `PushActionsTests` covers Review, Remind and Approve/Deny: no device check on opening, an old registration
or locked phone sending nothing, a 401 without retry, a lost answer never shown as approved, a passed deadline,
the completion called once, a tap kept across restore, reminder timing and every way a reminder is cancelled,
old payloads, an unknown row and the per-server setting. `BadgeStoreTests` covers the badge store: an older count is ignored, a
tombstoned binding stays ignored, the icon sums active bindings only, an
unknown, tombstoned or incomplete push shows the store total instead of its own
badge, an unseeded row stays out of the sum and is seeded on activation, a
stored binding does not undo a tombstone while a registration does, the
foreground repair of a lost tombstone, the fallback without the App Group
container, and sign-out tombstoning the binding before it is removed. Everything else is verified by running the app.

`UniversalLinksTests` covers links tapped in other apps: a cold start, the newest link winning, sign-out, no account,
several accounts, a refusal and a failed connection, an expired sign-in, the artifact on screen, an open sheet and an
unsent message on another server.

`OfflineArtifactTests` covers saved copies: unknown policy values, tokens and paths, partial and failed captures, a
policy that changes, sign-out during a capture, accounts and servers apart, a crash before the manifest, an unreadable
Keychain, the handler, the lock rule, checks and denials, the instance switch, the opening, links, and the layers failing closed.

`OfflineAutomaticTests` covers automatic copies: the 5 seconds, every condition and its end during a save, growth and
replacement, promotion, the manual save first, the byte limit while downloading, eviction and open readers, two servers, removal, and bounded passes.

`OfflineCommentsTests` covers comments of saved copies and comments written for later: denials, answers after a removal, sign-out
or revocation, limits, accounts apart, marks of the shown version only, posting a waiting comment by hand, and the reader's own world.

`OfflineSpaceTests` covers Spaces: a refused member, a nested Space, stopping, sign-out and the switch during a member, continuing
after a lost connection, the questions before metered data and 500 MB, removal, and the checks of the list.

`CommentOutboxTests` covers comments that send themselves: consent, a lost answer, the app killed before the answer, edits and discards
while sending, sign-out and other accounts, refusals, the switch, waits, a failed write, order and expiry.

`ArtifactCommentsTests` covers comments: rights and scope never widened by an unknown answer, form answers
left out, inert rendering, the captured version, a lost answer never posted twice, the check after the app was
killed, refusals keeping the draft, and drafts bound to one account and removed on sign-out.

`PassageTests` covers passages: the anchor the web would make, uncertain places never marked, the shape of every value
the script returns, a page that changes while it is read, nothing of an earlier document acting on a new one, and, in a
real web view, no handler or name in the page world and a link winning over a mark.

## Saved copies

A saved copy is a manifest and content-addressed files under `Application
Support/offline-artifacts/<origin digest>/<owner digest>/` (`blobs/`, `copies/<id>/manifest.json`,
`tmp/`, `clock.json`, `dates.json`, `removed.json`, `cleared`; the digests are those of `CommentDraftStore`), Data Protection *complete*, excluded
from backups. Every write goes through `OfflineScope` on one serial queue, off the main actor, and is refused once the account was
closed; whether it is closed is a separate lock that is never held while writing.
`AppModel.removeLocally` and a replaced sign-in purge first: the closing generation is raised, the folder
is renamed into `trash/`, then deleted. Files that cannot be read yet (protected data) are neither an empty shelf nor overwritten, and are read again when
protected data becomes available. The launch sweep removes `trash`, `tmp`, unreferenced files and
folders without an account, only when the Keychain answered (`AccountStoring.answered`).

**Capture** is native: `POST …/embed-codes {purpose:"embed"}` just before each document, then a `GET`
through `ReaderFetcher` (no bearer token, cookies, cache, redirects). It needs `200`, `text/html` and a CSP with
`sandbox` without `allow-same-origin`. `?t=` asset tokens are stripped and kept in memory for that one asset of this share, only when their claims say
`artasset`, this artifact and this hash; any other token, a signed token left in any stored bytes, images included, or the
code refuses the copy. Only `/_static/<name>`, `/_static/fonts/…`,
`/ds/<ref>/css` and `/p/<this share>/assets/<sha256>` found by the static scan are downloaded, with no query but
that token. A 404, media, attachment, pinned `/ds/…/css?v=`, absolute reader URL or a replay miss or a reference that cannot be decoded or is built by a script makes the copy
partial; a 5xx, 429 or lost connection fails it and stores nothing. Assets, and libraries and fonts fetched for this account in the last day, are reused from the store; an artifact is
at most 200 MB. The replay runs the copy in the locked-down
reader (8 seconds at most, one at a time) and only reports. `GET /api/artifacts/{id}` and `…/pages` are read again
before the commit and must be identical.

**The reader** (`OfflineLockdown`) needs all of: the handler's CSP, a rule list blocking everything but
`agnes-saved:`, `data:` and `blob:`, a default-deny navigation delegate, a non-persistent store behind a dead SOCKS
proxy without failover, WebRTC and WebTransport removed in the page world, no media capture and no message
handler in the page world. The proxy stops requests and lookups by host name; iOS does not send IP literals of the loopback and local network through it (measured), so those are stopped by the CSP and the rule list alone.
Before any author bytes a blank document of the same scheme and configuration proves an opaque origin and that WebRTC, WebTransport and
bridges are absent; a layer that fails is *unsafe* and refuses the save, a timeout only makes the copy partial. Media is `media-src 'none'`
and hidden behind a note; there is no Range support. A Page link resolves from the manifest: `home`, the Home Page's canonical id, a saved Page, and the aliases the capture asked the server about (at most 50 ids found in the document).
A link to a saved Page or artifact is followed natively without a touch; an external one needs a recent touch or an
assistive technology, always asks, and not again while asking or within 2 seconds of Cancel. After a definitive refusal the screen returns to
the saved copy by itself once a check clears it. The handler serves one document and its own resources by exact path, two
blob reads at a time, shared, at most 300 requests outstanding. Leaving the screen (`OfflineOwnerView`) closes the reader and ends the attempt; switching saved Pages does not. An ended sign-in (`expires_at`) locks its copies at once. A displayed copy closes at its deadline, on a clock change and on sign-out.

**Checks** run on foreground, on reconnect, when an unmetered path or normal power returns and hourly while the app stays in the foreground (5 minutes later when more than 25 were due), one after another, a copy at most hourly, and on every open of a saved
artifact. Opening checks only when the last check is over 5 minutes old. Only a readable answer counts; an unreadable one rests the copy for an hour. A `403` or `404` is a denial only from the instance origin with
`detail.error` or `detail.code`. A denial, trash, password, live data, a sheet or an expiry remove the
copy; a changed share or a lower version, or a definitive refusal of the running open, locks it (`suspended`) first; Pages are compared one by one. A capture that comes out partial never replaces a complete copy unless that copy is locked or no longer current: the old one stays, marked outdated, and an automatic retry waits an hour.
Newer content, and a locked copy whose check confirmed access, is captured in the foreground on an unmetered
network outside Low Data and Low Power Mode, else the copy is marked outdated.
The instance switch `artifact_offline_copies` (default off) arrives as `offline_copies` in `GET /api/artifacts/{id}`, so every
open, check and capture reads it, the capture once more just before its commit. It is kept in memory per server, never on
disk. Saving needs an explicit `true`. An explicit `false` in a `200` JSON answer for that artifact (`OfflineTerms`) cancels captures, raises
the account's policy generation so nothing more commits, locks the copies on disk and deletes them. A missing field offers nothing and
does not refresh the checked time, but deletes nothing. A phone without a connection learns nothing: its copies open until the 14-day lock.
A pass checks at most 25 due copies of all servers, the one checked or tried longest ago first.

**Automatic copies** (`kind: automatic`): `ArtifactScreen` reports a Page that is loaded, shown and current while the scene is
active; `OfflineLibrary.stayed` waits 5 seconds and the SwiftUI task is cancelled on leaving, hiding or another load. The save runs
in the same queue, one at a time; a manual save cancels it and puts it back behind itself. It needs an explicit `offered`, the
setting (`UserDefaults`, per server and person, default on), a passcode, the foreground, no constrained path, no Low Power Mode, and a base that is not manual (checked when asked,
when run, and in the store's commit). `OfflineBudget` counts the bytes of the whole save while they arrive: 5 MB on an expensive path, where the
replay is skipped and the Page is `unchecked`, 200 MB otherwise; its requests never use a constrained path, and an unmetered save never an expensive one.
The version saved is the current one, also when a newer one was published after the reading. On an unmetered path the artifact read is captured whole (`OfflineReach.whole`, `hasEveryPage` in the manifest); when it is too large or one of its documents cannot be read, only the Page is tried, and whole again after an hour.
A whole copy is compared with all Pages at a check, so a new Page is downloaded. On an expensive path (`readPage`) the manifest grows by the Page read and keeps the others untouched while sharing is the same and their version is not above the
server's. A Page with no gaps is replaced only by one with no gaps. A failure sets no activity. A lost connection rests that read 1 minute, then 5, and after three in a row
the whole account 5 minutes; another refusal rests that read an hour, except a 5 MB refusal once the path is unmetered, which is tried again at once. A read that was
stopped, or came during another Page's save, waits in memory (20 at most) and is checked and tried again, also by a timer at the end of its rest while the app is in the foreground; turning the setting off, removing it or signing out drops it.
Kept means a manual save that reuses the complete Pages it has; the automatic copy stays until that commit. A job carries a fence the store checks inside
the commit, so a cancelled one replaces nothing.
The size limit (1 GB of files no manual copy uses, with comments, per server and person) is decided inside the commit: copies opened earlier than this one make room, the least recently opened first,
never one opened later or held; when that is not enough nothing is written and the old copy stays. A save is not started when the copies opened later leave no room, and its download stops at that room; that refusal holds for a day or until a newer opening. Comments are written under the same rule, in one step with the room they need, or not at all until the next hourly read.
After each commit and around each pass the store also removes in its queue the copies whose last opening is 14 days old, and above the limit the least recently opened, stopping at one that is held.
Age is measured only with the server's time: the `Date` of the last check or save of this session that carried one.
Without one nothing is removed for age. `dates.json` holds two values per copy: `opened`, the phone's clock at the last opening, for the order of the list and the size limit, and `since`,
the server time from which the 14 days count. An opening on the phone clears `since` and the next server time sets it; an opening from the list raises both (`opened` by the offset between the phone's clock and the answer's `Date`), never lowers them, and leaves a `since` that is not set yet alone. A copy without `since` is never removed for age, so one opened without a connection stays up to 14 days after the phone connects again.
A row without a usable date says **kept**. It also holds the last attempted check of each copy. Automatic copies do not use the 30-day rule. A `dates.json` that cannot be read removes nothing and is read
again; a damaged one restarts the 14 days and removes nothing at that pass. **Remove all** and turning the switch off first write `cleared`, which empties the
account at the next read whatever happens to the app. The setting is a preference in `UserDefaults` and stays after sign-out.
An artifact that is held (an open `OfflineContent`, a running save) is never evicted; taking it and marking the copy evicted share one lock, so a
reader gets either the whole copy or none. Eviction and removal raise the policy generation before any file goes, and a finished save is
adopted only from a shelf read after the last raise.

**What was opened on the web** (`readRecent`): `GET /api/me/recent-artifacts?limit=100` (never on an expensive or constrained path), read when the app may save by itself on an unmetered path:
after the account is loaded, on foreground, when the path or power allows it again, and every 15 minutes by the one foreground timer (`armSchedule`), which also starts the hourly checks. A `403`, `404` or
unreadable answer means there is no list; it is asked again after an hour, other failures after 5 minutes. Without the answer's `Date` the list is not used. Rows that are not `accessible`, are trashed, have live data or are sheets, and openings older than 14 days
are skipped; the access itself is decided by the capture. When `offered` is not known yet it is learned from `GET /api/artifacts/{id}` of one listed artifact (at most 5 tries). One listed artifact
at a time is captured whole through the same queue, the newest opening first, when it has no copy or an automatic one that is not whole; a save asked for by the person goes first. Its result is taken only for the account opening it was asked for.
`ArtifactScreen` posts `POST …/opened` once per screen and artifact when a Page is loaded online and in view, an older version too (`ArtifactOpenings`); it is not retried or queued, and nothing here or in a saved copy posts it. `OfflineLibrary.reportOpening` owns the request: an artifact removed while it runs stays blocked until it has ended, and its removal time is then set a minute after that.
An artifact missing from the list removes nothing. `removed.json` holds what the person removed: the server time per artifact, and one for **Remove recently read** and **Remove all** (written into `cleared` first). The time is
the last server time plus the time since on a clock the person cannot set; without one in this session everything opened before the next server time is blocked. It is read when a listed artifact is queued and again inside the commit, cleared for an artifact by a commit of
a later opening, a reading in the app or a manual save, survives the switch being turned off, and goes with the account. The server keeps the earlier time of openings within 60 seconds, so a web opening that soon after one before the removal cannot be told from it and does not bring the copy back; the next one does. A damaged file blocks everything opened before the next server time.

**Comments** (their bytes count in the copy's size and the 1 GB limit) of a copy are `copies/<id>/comments.json`, so they go wherever the copy goes; reading them never writes the manifest. One
`GET …/comments?all_pages=true` per artifact (`AgnesAPI.offlineComments`, the strict reader of the checks) is split by the manifest's
Pages, one artifact after another, in the foreground, never on a constrained path (an automatic copy neither on an expensive one nor in Low Power Mode), at most 8 MB while it arrives, after a commit, a check (at most hourly) and a live listing. It is written only under the policy
generation and the copy it was asked for. A denial, also one a live listing got, hides the comments at once, fences a running read and removes the file; an answer limited to the person's own comments first removes a wider
set, whatever the free space, and a live listing of that kind does the same without another read; an answer over 8 MB leaves only a notice, because its scope is unknown; any other failure keeps it, a new copy takes over the file of the one it replaces when
sharing is the same. `ArtifactCommentsModel(readSaved:)` shows them; its backend (`OfflineCommentsBackend`) throws on every
call, so nothing can be sent through it. While a saved document is on screen and the path is up, a live model is tried every 30 seconds and replaces the saved one when it answers. Marks use `WebPassageScript`
in its own world of the locked-down reader; only offsets enter it. A draft written without a connection is an ordinary
`CommentDraft` with `place` and `later`; `CommentDraftScope.waiting` lists those, and `WaitingCommentsView` under **More** lists all of an account's.

**Marks of waiting comments.** A passage comment sent without a connection (`queueing`, not `held`) is marked in the saved and the live reader while it is queued, being posted, unconfirmed or refused: a lighter fill and a
dashed underline, in the same highlights, limits and taps as other marks and first among the 200. Only on its own Page and version, for its own account; what was only typed, or changed since Send, has none. `ArtifactCommentsModel.passageMarks` computes them
from the drafts, so a relaunch or a reload brings them back; a tap opens the waiting comment. Once the server lists an own open comment with the same passage, version and text, only that one is marked. A posted one keeps
its mark (`leaving`) until the list is read again, a discarded one loses it at once. The comments button shows that something waits and VoiceOver says how many; like other marks, these are not spoken inside the page.

**Comments that send themselves.** Only **Send** pressed without a connection adds `queueing` to the draft (`queuedAt`, state, reason, next try, tries), and it is announced only after the file is
written; typing, closing the composer and drafts of older builds have none and are never sent. `CommentOutbox` is the one sender: one comment at a time, each account's oldest `queuedAt` first, only while the
scene is active, the path is up and the account is current. It runs on activation, reconnection, sign-in, a new **Send** and its own timer, which is not a background task. A claim (`CommentDraftScope.claim`) takes
exactly the draft that was read, on the main actor; while it lasts composers cannot write the file and Discard is not offered, and each claim raises the revision of the draft, so a composer that read an earlier one
reads again instead of writing; every save, removal and Discard of a draft raises it too. An edit sets `held` at once, before any typing is saved later, and keeps `queuedAt`. Before the `POST`: `GET /api/artifacts/{id}` must say `offline_copies: true`, the list or thread is
read for the known ids, the account, the scope and the file are compared again, and the attempt is stored with the state `unconfirmed`. A comment with an attempt is only looked up, never posted, by the sender; a refused look-up (`403`, `404`, trash) keeps the attempt and the reason and ends the looking. A match must have the same mentions where the answer carries them.
`401` keeps it and ends the sign-in; `429`, and `5xx` before the `POST`, wait (`Retry-After`, at least 1 minute, doubling, at most 1 hour) and hold back the later comments of the same artifact; no connection, and a `POST` whose body never left the phone
(`SendWitness`), rest the account for 15 seconds, doubling, until the next reconnection; a `5xx`, `408` or lost answer of the `POST` itself is unknown; every other answer is a refusal, kept with its reason and not tried again.
A failed write rests the account and posts nothing. Sign-out closes the scope, so a late answer writes nothing. Files with `queueing` never expire. There are no replies to unsent comments: a reply needs the id of a thread the server listed.

**Spaces**: a Space whose `home_mode` is `index` is a manual copy with `index` and only its Pages as documents; a check reads `space-index` again and
replaces the list. An ordinary save that finds such a Space stops before any Page and starts `saveSpace`, which asks on metered data. While the banner of an earlier run is shown, that ordinary save is part of the run (`discovers`): the Space is *running* at once, and Stop or dismissing cancels it, so no member starts. `OfflineLibrary.saveSpace` saves it, then its unlocked members one after another through the ordinary manual save
(`nested`, so a member that opens on its list is refused as *space*). Its progress (`OfflineSpaceSave`) is in memory per account, so it ends with sign-out, the
switch or a relaunch; a member with a readable manual copy counts as saved, which is how the rest continues.
Members are ordinary manual copies and keep no memory of the Space. A run's requests refuse metered paths until the person agreed (`OfflineBudget`); the list itself is the same small request as the live list, and a member is bounded by what is left of 500 MB. A locked row is stored as its title.
A refusal of one member is kept with its reason; one that would repeat for every member stops the run.
A list whose members are not all readable manual copies offers **Save for offline** again (`OfflineLibrary.isIncomplete`); a member refused for what it is (password, sheet…) does not count, one that failed for now does; those refusals are kept in the manifest of the list (`settledMembers`) until that member's row changes or a run saves it. The banner continues through the ordinary save (`continueSpace`), which reads the home again; a run that finds a written home stops. A Space with a written home is saved without its members.
`OfflineFallback.index` shows the stored list. Whether a written home became a list is noticed at the next capture only.

**Row actions**: `OfflineRowAction.available` is the one list of actions for rows, the context menu, VoiceOver and **More**: one save action, **Stop** and **Remove**. `isPartial` is only a rule of replacement and is never shown.
The swipe to the right (`OfflineSwipe`) is a `UIPanGestureRecognizer` on a view of its own over the row's label, because `swipeActions` has no threshold and leaves a button open. It begins only for a movement to the right that is wider than it is tall and
starts 24 points or more from the screen's edge, and saves once at the end past 88 points, after it checked the row, the account and the action again. On a row that has nothing to save it only keeps a drag from opening the row, and in a pushed list it leaves the drag to the swipe back. Removing and stopping stay in the system's swipe to the left.

`429` backs off captures too. `401` ends the account as everywhere, which also removes its copies, as does a stored sign-in
that has expired at launch.

## Passages in the reader

`PassageText`, `PassageScript` and `PassageReader` live in `AgnesCore` (`clients/macos/Sources/AgnesCore/Passages/`),
shared with the Mac app's reader; each app keeps its own touch, click and menu handling. `PassageText` holds quotes,
anchors and their places in the rendered text (the rules of `review-helper.js` and `passage.js`), `PassageScript` the
script in its own content world and the checks of everything it returns, `PassageReader` the selection, marks, taps
and Show in text of one loaded document.

`PassageScript` runs in the content world `agnes-passages`, which the artifact's script cannot reach: it has its own
globals and built-ins, and DOM getters are taken from the prototypes so a named form field cannot replace them. The
only script message handler is registered in that world and carries one boolean, whether there is a selection. The
script reads the rendered text (the nodes `review-helper.js` reads), the selection offsets and, when they have no place
in it, at most 8,000 characters of the selection; at most 1,000,000 characters, 200,000 nodes and 500 ms. Above that a passage can only be quoted in a document comment.
`PassageText` decides in Swift where a quote is. Only offsets, how many of them are of waiting comments and a read token go in: no comment text, author or id. A
mark or **Show in text** is refused when the text is no longer the one that was read, a tap when the marked passage no
longer reads as its quote (a mark whose text changes is removed shortly after, later on a page that keeps changing), a selection message only makes the
app ask the current document, and
`PassageReader.generation` drops every answer that belongs to an earlier document. Marks are CSS Custom Highlights
(iOS 17.2 or later; without them there are no marks and no taps, the rest works), painted from copies of the ranges, so
a page that moves or removes them changes only what is painted, never which comment a tap opens. The page can see in
`CSS.highlights` and `adoptedStyleSheets` that something is highlighted and where, under a random name. A tap opens a
thread 350 ms later unless another touch, a selection, a link, a control, an element with a click attribute, a tab
index or a pointer cursor, or a link confirmation intervened; it never
changes what `ReaderLinkGate` allows.

## TestFlight

`.github/workflows/ios-testflight.yml` archives the Release configuration and
uploads it to App Store Connect. It runs by hand only (`workflow_dispatch`), on
`main` or a `v*` tag, builds the exact commit it was started on, and never
runs for a pull request.

### One-time setup in App Store Connect and GitHub

1. **App record.** In App Store Connect create the app with the bundle id
   `com.keboola.agnes.ios` (Apps, New App). Its name and SKU are yours to
   choose.
2. **App ID with Push Notifications.** In the Apple Developer account, Identifiers,
   make sure `com.keboola.agnes.ios` is an explicit App ID and has the
   **Push Notifications** capability enabled. Without it the export cannot
   be signed with `aps-environment`. Leave
   **Broadcast Capability** off (it is for Live Activities broadcast
   channels, which the app does not use). Enabling the capability
   invalidates the App ID's existing provisioning profiles; the workflow's
   cloud signing (`-allowProvisioningUpdates`) creates new ones on the next
   build, and a local Xcode build with automatic signing does the same.
   Enable **Associated Domains** on the same App ID: the workflow stops before
   the upload when the app does not carry exactly the two `applinks:` hosts, or
   its `application-identifier` is not `<team id>.com.keboola.agnes.ios`.
3. **Notification extension and App Group.** Register the App Group
   `group.com.keboola.agnes.ios` (Identifiers, App Groups), the explicit App ID
   `com.keboola.agnes.ios.notification-service`, and enable **App Groups** with
   that group on both App IDs. Cloud signing can create a missing App ID and
   switch the capability on, but it is not reliable at creating a new group
   container and assigning it, so do this by hand once before the first
   archive with the extension. The workflow archives without a certificate and
   signs the archive ad hoc with the entitlements files, so a run does not add
   an Apple Development certificate to the account (the account allows only
   a limited number). The export signs both bundles with the cloud-managed
   distribution certificate. The workflow stops before the upload when the app
   or the extension lacks the group, or the app lacks the production
   `aps-environment`. An embedded framework or another extension needs its own
   signing line in that step.
4. **Team API key.** In App Store Connect, Users and Access, Integrations, App
   Store Connect API, Team Keys: create a key with the **Admin** role (cloud
   signing needs it). Download the `.p8` once; note the key id and the issuer id.
5. **GitHub environment.** In the repository settings create the environment
   `ios-testflight`, restrict deployment to the `main` branch and `v*` tags,
   and add the secrets `IOS_ASC_KEY_P8_BASE64` (`base64 -i AuthKey_XXXX.p8`),
   `IOS_ASC_KEY_ID`, `IOS_ASC_ISSUER_ID` and `IOS_TEAM_ID` (the 10-character
   Apple team id). Add required reviewers if uploads should need approval.

### Run it

Actions, **iOS TestFlight**, **Run workflow**, branch `main` (or a `v*` tag).
Or `gh workflow run ios-testflight.yml --ref main`. The version is the
`pyproject.toml` version; the build number is
`<run id / 1000000>.<run id % 1000000>.<attempt>`, so a re-run is a new build.
The workflow needs a macOS runner with Xcode 27.1 or later and the iOS 27.1 SDK
(an older SDK runs windowed on the iPhone Duo); the app itself still targets iOS 17.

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

### Push notifications on a Keboola instance

The app only receives notifications from an instance whose admin has set up
Apple push. A push key serves every instance that pushes to this app; each
instance needs its own copy of the key in its vault, its own settings and its
own switch.

1. **Once per Apple team:** in the Apple Developer account, Keys, create a key
   with **Apple Push Notifications service (APNs)**, team scoped, and download
   its `.p8` (Apple offers the download once); note the key id and the
   10-character team id. Either enable one key for **Sandbox & Production**
   (what Keboola uses; Apple still supports such keys), or create one key per
   environment, Apple's default for a new key. The server keeps the two
   environments' key ids and keys independently, so both shapes work.
2. **On each instance,** in `/admin/server-config` set `push.apns`: `team_id`,
   `topic` (`com.keboola.agnes.ios`), `production_key_id` and
   `sandbox_key_id` (the same id twice for a Sandbox & Production key). Release
   builds, including TestFlight and the App Store, register as **production**;
   Debug builds as **sandbox** (`project.yml`, see *Push notifications on a
   device* above).
3. Store the key of each environment from its file (the same file twice for a
   Sandbox & Production key):

   ```bash
   agnes admin push-secret set production --value-stdin < /path/to/apns-key.p8
   agnes admin push-secret set sandbox --value-stdin < /path/to/apns-key.p8
   agnes admin push-secret status
   ```

   `status` shows `set` or `unset` per environment. A `.p8` key has several
   lines, so `set` reads it only from stdin; without `--value-stdin` it exits
   and prints this form.
4. Turn on the `push_notifications` switch (config key `push.apns.enabled`).

A registration needs only its own environment: until the switch, the team id,
that environment's key id and its key are all set, the instance answers
`503 push_not_enabled` to a phone of that environment, and the app shows no
notifications and does not retry until it is relaunched or someone signs in
again. The server checks only that these values are present, not that Apple
accepts the combination of team, key and topic; a mismatch shows up as failed
deliveries. See
`app/user_docs/push-notifications.md` for the admin description.

Nothing in the code limits push by where an instance runs. Whether Keboola's
key goes to instances it does not operate is a policy question; the proposed
answer is no, which would leave a self-hosted instance without push to the
published app (the app still works against it, without notifications). That is
an open decision, described in
[`docs/architecture.md`](../../docs/architecture.md#iphone-push-and-human-decisions).

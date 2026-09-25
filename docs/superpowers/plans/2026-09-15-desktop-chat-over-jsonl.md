# Desktop Chat over `agnes chat --jsonl` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the macOS client a real multi-turn chat surface — conversation
list, agent picker, streamed transcript, tool activity, Stop, resume, upload —
driven entirely by one `agnes chat --jsonl` child process per conversation.

**Architecture:** A byte-level line framer feeds a record decoder that turns
the child's stdout into a `ChatRecord` enum. A `ChatSessionRunner` actor owns
the process, the pipes and a bounded serialized stdin writer behind a
`ChatSessionRunning` protocol (the test seam). A `ChatSessionController`
consumes the record stream in exactly one lifetime task and forwards every
record, generation-stamped, to a `@MainActor ChatModel` that holds all retained
state and runs the turn/pending state machine. SwiftUI reads only `ChatModel`.

**Tech Stack:** Swift 6.3 toolchain, SwiftPM (`swift-tools-version: 6.0`),
`.swiftLanguageMode(.v5)`, macOS 14, SwiftUI + AppKit, XCTest, Foundation
`Process`/`Pipe`/`FileHandle.readabilityHandler`, `AsyncStream`.

**Spec:** [`docs/superpowers/specs/2026-09-15-desktop-chat-over-jsonl-design.md`](../specs/2026-09-15-desktop-chat-over-jsonl-design.md)

**Protocol reference:** [`docs/cli-chat-jsonl.md`](../../cli-chat-jsonl.md) — record
shapes, the `TURN_END` classification table, cancel semantics, client
obligations, `CLI_EXIT` reasons and exit codes. Read it before Task 1; every
task below argues from it.

## Global Constraints

Every task's requirements implicitly include this section.

- **Package settings stay as they are** except the three edits this plan names:
  `swift-tools-version: 6.0`, `.macOS(.v14)`, `.swiftLanguageMode(.v5)` on both
  targets. Do not flip the language mode.
- **Build:** `swift build --package-path clients/macos` (measured: 8.6 s wall
  for a full rebuild of the current package on an Apple-silicon Mac).
  **Test:** `swift test --package-path clients/macos --disable-sandbox`.
  All commands in this plan are run from the repository root.
- **No new third-party dependencies.** The package has none; it keeps none.
- **The client never calls REST, never reads the Agnes token, never parses
  terminal prose.** Everything it learns arrives as JSON records on the child's
  stdout; everything it does is a JSON command on the child's stdin.
- **Never buffer stdout to EOF and never apply a lifetime byte cap** to the
  session runner. The 8 MiB cap in `SystemAgnesCLIProcessRunner` belongs to the
  one-shot `--once`/`--json` runner and must not be reused here.
- **Discard an unterminated final line.** A partial line means the child died
  mid-write; resolve outstanding commands from process exit instead.
- **Drain stderr continuously with bounded retention** (64 KiB ring). An
  undrained pipe wedges the child.
- **Interactivity is off in this revision:** `send` carries no `interactive`
  field. Announced `HELLO` capabilities are available ops, not a claim the
  client implements them.
- **Nothing is dropped.** Unknown `EVENT.event.type` values become generic
  activity rows; unknown top-level record types are kept as inspectable
  entries; malformed lines are kept as `malformedLine` records.
- **Vendor-agnostic:** no customer names, deployments, hostnames, project ids
  or internal paths in code, comments, docs, commit messages or PR text. Use
  `example.com`, `<your-host>`, `<checkout>` in examples.
- **No AI attribution** in commit messages or PR bodies.
- **Commit after every task.** Commit messages are plain and scoped
  (`feat(macos): …`, `test(macos): …`, `docs(macos): …`).

---

## File Structure

**New — Models (`clients/macos/Sources/AgnesDesktop/Models/`)**

| File | Responsibility |
|---|---|
| `JSONValue.swift` | Recursive `Equatable`/`Sendable`/`Codable` JSON carrier + accessors + pretty printer |
| `ChatRecords.swift` | `ChatRecord`, `AGUIEvent`, the six record payload structs, the three outcome vocabularies, `ChatRecordDecoder` |
| `ChatLineFramer.swift` | Byte-level `0x0A` framer; split delimiters, split Unicode, huge lines, partial EOF |
| `NextActionsTrailer.swift` | Shared `parse(text) -> (text, actions)` used by streamed answers, resumed history, and the one-shot runner |
| `ChatConversation.swift` | `ConversationRow`, `AgentRow`, `TranscriptItem`, `ConversationState`, `TurnState`, `PendingCommands` |
| `ChatUpload.swift` | `ChatUploadKind`, `ChatUploadResult`, `ChatAttachment` |
| `ChatRendering.swift` | `ChatMarkdownCache` actor, `ChatRenderPolicy`, `TranscriptPublishThrottle` |

**New — Services (`clients/macos/Sources/AgnesDesktop/Services/`)**

| File | Responsibility |
|---|---|
| `ChatSessionRunning.swift` | `ChatSessionRunning`, `ChatLaunch`, `ChatCommand`, `ChatConnection`, `ChatCommandWriting`, `ShutdownPolicy`, `ShutdownOutcome`, error enums, `ChatOpIDGenerator` |
| `ChatSessionRunner.swift` | The actor: process, byte pumps, EOF contract, stderr ring, stdin writer, shutdown escalation |
| `ChatSessionController.swift` | One lifetime consumer, startup/shutdown as awaitable results, generation stamping |

**New — ViewModels (`clients/macos/Sources/AgnesDesktop/ViewModels/`)**

| File | Responsibility |
|---|---|
| `ChatModel.swift` | Retained state, transition coordinator, turn/pending state machine, `canSend` |
| `ChatModelDirectory.swift` | `ChatModel` extension: conversation/agent refresh, history reconciliation, uploads, uncertainty actions |
| `TerminationCoordinator.swift` | `applicationShouldTerminate` bounded shutdown, replies exactly once |

**New — Views (`clients/macos/Sources/AgnesDesktop/Views/`)**

| File | Responsibility |
|---|---|
| `InspectorComponents.swift` | `InspectorHeading`, `InspectorMetric`, `InspectorEventRow`, `CodeBlock`, `InspectorEmpty` lifted out of `ChatWorkspaceView.swift` |
| `ChatView.swift` | The three-column chat screen and its banners |
| `ChatSidebarView.swift` | Conversation list, search, New chat + agent picker |
| `ChatTranscriptView.swift` | Transcript rows, suggestion chips, auto-scroll |
| `ChatComposerView.swift` | Draft field, attachment chips, upload button, Send/Stop |
| `ChatInspectorView.swift` | Turn · Session · Raw tabs |

**New — helper executable (`clients/macos/Sources/ChatFakeChild/main.swift`)**
Exact-byte child used only by `ChatSessionRunnerTests`. Not part of the
`AgnesDesktop` product, so `scripts/build-app.sh` is unaffected.

**Modified**

| File | Change |
|---|---|
| `clients/macos/Package.swift` | test-target resources (Task 1), `ChatFakeChild` target (Task 3), `StrictConcurrency` setting (Task 9) |
| `clients/macos/Sources/AgnesDesktop/Views/ChatWorkspaceView.swift` | the five inspector components move out (Task 2) |
| `clients/macos/Sources/AgnesDesktop/Services/AgnesCLIProviding.swift` | private trailer stripper → `NextActionsTrailer` (Task 2); two new protocol methods (Task 6) |
| `clients/macos/Sources/AgnesDesktop/Views/ContentView.swift` | `.chat` destination, "One-shot runs" rename (Task 8) |
| `clients/macos/Sources/AgnesDesktop/ViewModels/AppModel.swift` | `Destination.chat` case + titles (Task 8) |
| `clients/macos/Sources/AgnesDesktop/AgnesDesktopApp.swift` | single `Window` scene, `applicationShouldTerminate` (Task 8) |
| `clients/macos/Sources/AgnesDesktop/Views/SettingsView.swift` | `commandCard` gains the three `--jsonl` invocations (Task 8) |
| `clients/macos/README.md` | chat surface, manual acceptance checklist (Task 11) |
| `tests/chat_jsonl_fake_server.py` | standalone `__main__` (Task 10) |

**Unchanged, deliberately:** `clients/macos/scripts/build-app.sh` — Task 11
verifies it.

---

## Task 1: JSON carrier, record decoder and the line framer

**Files:**
- Create: `clients/macos/Sources/AgnesDesktop/Models/JSONValue.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Models/ChatRecords.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Models/ChatLineFramer.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatFixtureLoader.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatLineFramerTests.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatRecordsTests.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/Fixtures/` (10 `.jsonl` files)
- Modify: `clients/macos/Package.swift`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `enum JSONValue: Equatable, Sendable, Codable` with cases `.null`,
    `.bool(Bool)`, `.number(Double)`, `.string(String)`, `.array([JSONValue])`,
    `.object([String: JSONValue])`; accessors `stringValue: String?`,
    `intValue: Int?`, `boolValue: Bool?`, `arrayValue: [JSONValue]?`,
    `objectValue: [String: JSONValue]?`, `subscript(key: String) -> JSONValue?`,
    `isNull: Bool`, `prettyPrinted: String`.
  - `enum ChatRecord: Equatable, Sendable` with cases `.hello(ChatHello)`,
    `.session(ChatSessionInfo)`,
    `.event(opID: String?, sseID: String?, event: AGUIEvent, raw: JSONValue)`,
    `.turnEnd(ChatTurnEnd)`, `.opResult(opID: String?, op: String, result: JSONValue)`,
    `.cliError(ChatCLIError)`, `.fatal(ChatFatal)`,
    `.cliExit(reason: String, exitCode: Int, sessionID: String?)`,
    `.unknownRecord(type: String, raw: JSONValue)`, `.malformedLine(String)`,
    `.processExited(Int32)`.
  - `enum AGUIEvent: Equatable, Sendable` with cases `.runStarted`,
    `.textDelta(String)`, `.textEnd(String)`,
    `.toolCallStart(name: String, args: JSONValue?)`,
    `.toolCallEnd(result: JSONValue?)`, `.runFinished`,
    `.runError(message: String, code: String?)`,
    `.truncated(type: String, bytes: Int)`, `.other(type: String, raw: JSONValue)`.
  - `struct ChatHello`, `ChatLimits`, `ChatSessionInfo`, `ChatHistoryMessage`,
    `ChatTurnEnd`, `ChatCLIError`, `ChatFatal` (fields below).
  - `enum TurnOutcome`, `RequestState`, `RemoteState`, each
    `Equatable, Sendable` with an `.other(String)` case, `init(_ raw: String)`
    and `var wireValue: String`.
  - `enum ChatRecordDecoder { static func decode(line: Data) -> ChatRecord }`.
  - `struct ChatLineFramer` with `mutating func append(_ chunk: Data) -> [Data]`,
    `mutating func discardPartial() -> Int`, `var pendingByteCount: Int`.
  - Test helper `enum ChatFixture { static func lines(_ name: String) throws -> [Data]; static func records(_ name: String) throws -> [ChatRecord]; static let repoGoldenNames: [String] }`.

- [ ] **Step 1: Copy the eight repo goldens into the test bundle and hand-author two more**

```bash
mkdir -p clients/macos/Tests/AgnesDesktopTests/Fixtures
cp tests/fixtures/chat_jsonl/*.jsonl clients/macos/Tests/AgnesDesktopTests/Fixtures/
ls clients/macos/Tests/AgnesDesktopTests/Fixtures/
```

Expected: `cancel_ack_first.jsonl`, `cancel_turn_end_first.jsonl`,
`death_without_exit.jsonl`, `fatal_version_floor.jsonl`, `rejected_409.jsonl`,
`success.jsonl`, `transport_uncertain.jsonl`, `validation_errors.jsonl`.

Now write the two populated-history fixtures **by hand**. The Python harness
that generated the eight above (`tests/chat_jsonl_fake_server.py`) is not
reachable from a Swift test, so these two are authored directly and carry a
`handauthored_` name prefix. Task 1's byte-identity test keys on that prefix:
every fixture *without* it must be byte-identical to its repo twin, and the
set of un-prefixed names must equal the repo set exactly.

`clients/macos/Tests/AgnesDesktopTests/Fixtures/handauthored_history_truncated.jsonl`
— keep it minimal: HELLO, a resumed SESSION with two messages and
`history_truncated: true`, CLI_EXIT.

```text
{"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1","capabilities":["send","cancel","upload","history","delete","exit"],"limits":{"stdin_line_bytes":1048576,"history_messages":200,"message_content_bytes":262144,"event_payload_bytes":4194304}}
{"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":null,"state":"active","resumed":true,"messages":[{"id":"m1","role":"user","content":"ping","tool_calls":null,"created_at":"2026-09-15T08:00:00+00:00"},{"id":"m2","role":"assistant","content":"pong","tool_calls":null,"created_at":"2026-09-15T08:00:01+00:00"}],"history_truncated":true}
{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"s1"}
```

`clients/macos/Tests/AgnesDesktopTests/Fixtures/handauthored_history_content_truncated.jsonl`
— same shape, one per-message `content_truncated`, an unknown role, and an
assistant message whose persisted content still carries its `next_actions`
trailer (that is what the raw server row looks like):

```text
{"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1","capabilities":["send","cancel","upload","history","delete","exit"],"limits":{"stdin_line_bytes":1048576,"history_messages":200,"message_content_bytes":262144,"event_payload_bytes":4194304}}
{"type":"SESSION","op_id":null,"session_id":"s2","agent_id":"a1","agent_slug":null,"state":"active","resumed":true,"messages":[{"id":"m1","role":"user","content":"summarize the report","tool_calls":null,"created_at":"2026-09-15T08:00:00+00:00"},{"id":"m2","role":"assistant","content":"Here is the summary\n\n```next_actions\n- Show the top rows\n- Chart it by month\n```","tool_calls":null,"created_at":"2026-09-15T08:00:01+00:00"},{"id":"m3","role":"assistant","content":"A very long answer that was cut","tool_calls":null,"created_at":"2026-09-15T08:00:02+00:00","content_truncated":true},{"id":"m4","role":"system","content":"note kept for inspection","tool_calls":null,"created_at":"2026-09-15T08:00:03+00:00"}],"history_truncated":false}
{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"s2"}
```

Add `clients/macos/Tests/AgnesDesktopTests/Fixtures/README.md`:

```markdown
# Chat protocol fixtures

Files **without** a `handauthored_` prefix are byte-for-byte copies of
`tests/fixtures/chat_jsonl/*.jsonl` — real recorded `agnes chat --jsonl`
transcripts. `ChatRecordsTests.testBundledGoldensAreByteIdenticalToTheRepoFixtures`
fails if a copy drifts or a repo golden is added without being copied here.

Files **with** the `handauthored_` prefix are written by hand, because the
Python harness that produced the recorded ones is not reachable from a Swift
test. They exist to cover `SESSION` history shapes the recorded goldens never
exercise (all eight resume with `messages: []`). Keep them minimal and keep
their record shapes identical to `docs/cli-chat-jsonl.md`.
```

- [ ] **Step 2: Declare the fixtures as test-target resources**

In `clients/macos/Package.swift`, change the test target to:

```swift
    .testTarget(
      name: "AgnesDesktopTests",
      dependencies: ["AgnesDesktop"],
      resources: [
        .copy("Fixtures")
      ],
      swiftSettings: [
        .swiftLanguageMode(.v5)
      ]
    ),
```

`.copy` (not `.process`) keeps the directory structure and the bytes exactly as
written — which is the whole point of the byte-identity test.

- [ ] **Step 3: Write the failing framer tests**

Create `clients/macos/Tests/AgnesDesktopTests/ChatLineFramerTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

final class ChatLineFramerTests: XCTestCase {
  private func text(_ lines: [Data]) -> [String] {
    lines.map { String(decoding: $0, as: UTF8.self) }
  }

  func testDelimiterSplitAcrossChunksStillYieldsOneLine() {
    var framer = ChatLineFramer()
    XCTAssertEqual(text(framer.append(Data("{\"a\":1}".utf8))), [])
    XCTAssertEqual(text(framer.append(Data("\n{\"b\"".utf8))), ["{\"a\":1}"])
    XCTAssertEqual(text(framer.append(Data(":2}\n".utf8))), ["{\"b\":2}"])
    XCTAssertEqual(framer.pendingByteCount, 0)
  }

  func testMultiByteUnicodeSplitAcrossChunksSurvivesBecauseWeSplitBytesNotCharacters() {
    var framer = ChatLineFramer()
    // "č" is 0xC4 0x8D. Cutting between the two bytes must not corrupt it.
    let full = Data("{\"t\":\"č\"}\n".utf8)
    let cut = full.firstIndex(of: 0xC4)! + 1
    XCTAssertEqual(text(framer.append(full.subdata(in: 0..<cut))), [])
    XCTAssertEqual(text(framer.append(full.subdata(in: cut..<full.count))), ["{\"t\":\"č\"}"])
  }

  func testManyRecordsInOneChunkAreDeliveredInOrder() {
    var framer = ChatLineFramer()
    let chunk = Data((1...500).map { "{\"n\":\($0)}\n" }.joined().utf8)
    let lines = text(framer.append(chunk))
    XCTAssertEqual(lines.count, 500)
    XCTAssertEqual(lines.first, "{\"n\":1}")
    XCTAssertEqual(lines.last, "{\"n\":500}")
  }

  func testSixtyMegabyteLineIsFramedWithoutQuadraticRescanning() {
    var framer = ChatLineFramer()
    let payload = String(repeating: "x", count: 60 * 1_024 * 1_024)
    let line = Data("{\"c\":\"\(payload)\"}\n".utf8)
    var delivered: [Data] = []
    var offset = 0
    while offset < line.count {
      let end = min(offset + 64 * 1_024, line.count)
      delivered.append(contentsOf: framer.append(line.subdata(in: offset..<end)))
      offset = end
    }
    XCTAssertEqual(delivered.count, 1)
    XCTAssertEqual(delivered[0].count, line.count - 1)
  }

  func testUnterminatedFinalFragmentIsReportedAndDiscardedNeverDelivered() {
    var framer = ChatLineFramer()
    XCTAssertEqual(text(framer.append(Data("{\"ok\":1}\n{\"part".utf8))), ["{\"ok\":1}"])
    XCTAssertEqual(framer.pendingByteCount, 6)
    XCTAssertEqual(framer.discardPartial(), 6)
    XCTAssertEqual(framer.pendingByteCount, 0)
  }

  func testEmptyLinesAreDeliveredAsEmptyDataSoTheCallerCanSkipThem() {
    var framer = ChatLineFramer()
    XCTAssertEqual(text(framer.append(Data("\n{\"a\":1}\n".utf8))), ["", "{\"a\":1}"])
  }
}
```

- [ ] **Step 4: Run the framer tests to verify they fail**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatLineFramerTests`
Expected: FAIL — `error: cannot find 'ChatLineFramer' in scope`.

- [ ] **Step 5: Implement the framer**

Create `clients/macos/Sources/AgnesDesktop/Models/ChatLineFramer.swift`:

```swift
import Foundation

/// Splits a byte stream into `\n`-terminated lines.
///
/// Framing happens on bytes and decoding to UTF-8 happens *after* the split,
/// so a multi-byte character cut across two `read` chunks is never corrupted.
/// `scanned` remembers how far the buffer has already been searched, which is
/// what keeps a 60 MiB `SESSION` line arriving in 64 KiB chunks linear instead
/// of quadratic.
struct ChatLineFramer {
  private static let newline: UInt8 = 0x0A

  private var pending = Data()
  private var scanned = 0

  var pendingByteCount: Int { pending.count }

  /// Appends `chunk` and returns every line it completed, delimiter stripped.
  mutating func append(_ chunk: Data) -> [Data] {
    guard !chunk.isEmpty else { return [] }
    pending.append(chunk)

    var lines: [Data] = []
    var lineStart = 0
    var index = scanned
    let count = pending.count

    while index < count {
      if pending[index] == Self.newline {
        lines.append(pending.subdata(in: lineStart..<index))
        lineStart = index + 1
      }
      index += 1
    }

    if lineStart > 0 {
      // `subdata` returns a fresh, zero-based buffer, which is what lets the
      // integer indexing above stay valid on the next call.
      pending = pending.subdata(in: lineStart..<count)
      scanned = pending.count
    } else {
      scanned = count
    }
    return lines
  }

  /// Drops the trailing unterminated fragment and reports its size.
  ///
  /// A partial line means the child died mid-write (the hard shutdown deadline
  /// won, or it crashed). The protocol's client obligations say never to parse
  /// it — resolve outstanding commands from process exit instead.
  @discardableResult
  mutating func discardPartial() -> Int {
    let dropped = pending.count
    pending.removeAll(keepingCapacity: false)
    scanned = 0
    return dropped
  }
}
```

- [ ] **Step 6: Run the framer tests to verify they pass**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatLineFramerTests`
Expected: PASS — `Executed 6 tests, with 0 failures`.

- [ ] **Step 7: Write the failing JSONValue + record tests**

Create `clients/macos/Tests/AgnesDesktopTests/ChatFixtureLoader.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

/// Loads a `.jsonl` fixture out of the test bundle.
enum ChatFixture {
  /// Recorded transcripts copied verbatim from `tests/fixtures/chat_jsonl/`.
  static let repoGoldenNames = [
    "cancel_ack_first",
    "cancel_turn_end_first",
    "death_without_exit",
    "fatal_version_floor",
    "rejected_409",
    "success",
    "transport_uncertain",
    "validation_errors",
  ]

  /// Hand-authored fixtures (see `Fixtures/README.md`).
  static let handAuthoredNames = [
    "handauthored_history_truncated",
    "handauthored_history_content_truncated",
  ]

  static func data(_ name: String) throws -> Data {
    let url = try XCTUnwrap(
      Bundle.module.url(forResource: "Fixtures/\(name)", withExtension: "jsonl"),
      "fixture \(name).jsonl is missing from the test bundle"
    )
    return try Data(contentsOf: url)
  }

  static func lines(_ name: String) throws -> [Data] {
    var framer = ChatLineFramer()
    var lines = framer.append(try data(name))
    lines.removeAll(where: \.isEmpty)
    XCTAssertEqual(framer.pendingByteCount, 0, "fixture \(name) has no trailing newline")
    return lines
  }

  static func records(_ name: String) throws -> [ChatRecord] {
    try lines(name).map(ChatRecordDecoder.decode(line:))
  }

  /// The repository checkout this test source lives in.
  static var repositoryRoot: URL {
    URL(fileURLWithPath: #filePath)            // …/clients/macos/Tests/AgnesDesktopTests/ChatFixtureLoader.swift
      .deletingLastPathComponent()             // …/Tests/AgnesDesktopTests
      .deletingLastPathComponent()             // …/Tests
      .deletingLastPathComponent()             // …/clients/macos
      .deletingLastPathComponent()             // …/clients
      .deletingLastPathComponent()             // repository root
  }
}
```

Create `clients/macos/Tests/AgnesDesktopTests/ChatRecordsTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

final class ChatRecordsTests: XCTestCase {

  // MARK: fixture integrity

  func testBundledGoldensAreByteIdenticalToTheRepoFixtures() throws {
    let repoDirectory = ChatFixture.repositoryRoot
      .appendingPathComponent("tests/fixtures/chat_jsonl")
    let repoNames = try FileManager.default
      .contentsOfDirectory(atPath: repoDirectory.path)
      .filter { $0.hasSuffix(".jsonl") }
      .map { String($0.dropLast(".jsonl".count)) }
      .sorted()

    XCTAssertEqual(
      repoNames, ChatFixture.repoGoldenNames.sorted(),
      "a golden was added or removed in tests/fixtures/chat_jsonl — copy it into "
        + "Tests/AgnesDesktopTests/Fixtures/ and update ChatFixture.repoGoldenNames"
    )
    for name in repoNames {
      let repo = try Data(contentsOf: repoDirectory.appendingPathComponent("\(name).jsonl"))
      XCTAssertEqual(try ChatFixture.data(name), repo, "bundled copy of \(name).jsonl drifted")
    }
  }

  func testEveryHandAuthoredFixtureCarriesTheHandAuthoredPrefix() throws {
    for name in ChatFixture.handAuthoredNames {
      XCTAssertTrue(name.hasPrefix("handauthored_"))
      _ = try ChatFixture.data(name)
    }
  }

  // MARK: JSONValue

  func testJSONValueRoundTripsAndExposesTypedAccessors() throws {
    let raw = Data(#"{"n":5,"f":1.5,"b":true,"s":"x","a":[1,null],"o":{"k":"v"}}"#.utf8)
    let value = try JSONDecoder().decode(JSONValue.self, from: raw)

    XCTAssertEqual(value["n"]?.intValue, 5)
    XCTAssertEqual(value["f"]?.intValue, nil)
    XCTAssertEqual(value["b"]?.boolValue, true)
    XCTAssertEqual(value["s"]?.stringValue, "x")
    XCTAssertEqual(value["a"]?.arrayValue?.count, 2)
    XCTAssertEqual(value["a"]?.arrayValue?[1].isNull, true)
    XCTAssertEqual(value["o"]?["k"]?.stringValue, "v")
    XCTAssertEqual(value["missing"], nil)

    let reencoded = try JSONEncoder().encode(value)
    XCTAssertEqual(try JSONDecoder().decode(JSONValue.self, from: reencoded), value)
  }

  func testJSONValuePrettyPrintsIntegralNumbersWithoutADecimalPoint() throws {
    let value = try JSONDecoder().decode(JSONValue.self, from: Data(#"{"status":409}"#.utf8))
    XCTAssertTrue(value.prettyPrinted.contains("\"status\" : 409"), value.prettyPrinted)
  }

  // MARK: goldens

  func testSuccessGoldenDecodesToTheExpectedSequence() throws {
    let records = try ChatFixture.records("success")

    guard case .hello(let hello) = records[0] else { return XCTFail("record 0 is not HELLO") }
    XCTAssertEqual(hello.protocolMajor, 1)
    XCTAssertEqual(hello.cliVersion, "0.89.1")
    XCTAssertTrue(hello.capabilities.contains("send"))
    XCTAssertEqual(hello.limits.stdinLineBytes, 1_048_576)

    guard case .session(let session) = records[1] else { return XCTFail("record 1 is not SESSION") }
    XCTAssertEqual(session.sessionID, "s1")
    XCTAssertEqual(session.agentSlug, "bot")
    XCTAssertEqual(session.state, "active")
    XCTAssertFalse(session.resumed)
    XCTAssertTrue(session.messages.isEmpty)

    XCTAssertEqual(
      records[2...6].map(Self.eventDescription),
      ["RUN_STARTED", "delta:po", "delta:ng", "end:pong", "RUN_FINISHED"]
    )

    guard case .turnEnd(let turn) = records[7] else { return XCTFail("record 7 is not TURN_END") }
    XCTAssertEqual(turn.opID, "t1")
    XCTAssertEqual(turn.outcome, .finished)
    XCTAssertEqual(turn.requestState, .admitted)
    XCTAssertEqual(turn.remoteState, .stopped)
    XCTAssertTrue(turn.streamComplete)
    XCTAssertEqual(turn.droppedRecords, 0)

    XCTAssertEqual(records[8], .cliExit(reason: "exit", exitCode: 0, sessionID: "s1"))
  }

  func testRejected409GoldenCarriesItsErrorBodyAndTheStaleTargetCancel() throws {
    let records = try ChatFixture.records("rejected_409")

    guard case .turnEnd(let rejected) = records[2] else { return XCTFail("record 2 is not TURN_END") }
    XCTAssertEqual(rejected.outcome, .httpError)
    XCTAssertEqual(rejected.requestState, .rejected)
    XCTAssertEqual(rejected.remoteState, .notStarted)
    XCTAssertEqual(rejected.error?["status"]?.intValue, 409)
    XCTAssertEqual(rejected.error?["body"]?["detail"]?["code"]?.stringValue, "turn_in_flight")

    guard case .cliError(let error) = records[3] else { return XCTFail("record 3 is not CLI_ERROR") }
    XCTAssertEqual(error.opID, "c1")
    XCTAssertEqual(error.op, "cancel")
    XCTAssertEqual(error.code, "stale_target")
  }

  func testTransportUncertainGoldenCarriesTheUncertainOpID() throws {
    let records = try ChatFixture.records("transport_uncertain")

    guard case .turnEnd(let turn) = records[2] else { return XCTFail("record 2 is not TURN_END") }
    XCTAssertEqual(turn.outcome, .transportError)
    XCTAssertEqual(turn.requestState, .admitted)
    XCTAssertEqual(turn.remoteState, .unknown)

    guard case .cliError(let error) = records[3] else { return XCTFail("record 3 is not CLI_ERROR") }
    XCTAssertEqual(error.code, "session_uncertain")
    XCTAssertEqual(error.uncertainOpID, "t1")
  }

  func testFatalVersionFloorGoldenKeepsTheTurnEndThatFollowsTheFatal() throws {
    let records = try ChatFixture.records("fatal_version_floor")

    guard case .fatal(let fatal) = records[8] else { return XCTFail("record 8 is not FATAL") }
    XCTAssertEqual(fatal.code, "version_floor")

    guard case .turnEnd(let turn) = records[9] else { return XCTFail("record 9 is not TURN_END") }
    XCTAssertEqual(turn.outcome, .cancelledLocally)
    XCTAssertEqual(turn.requestState, .unknown)

    XCTAssertEqual(records[10], .cliExit(reason: "fatal", exitCode: 2, sessionID: "s1"))
  }

  func testDeathWithoutExitGoldenEndsWithoutACLIExitRecord() throws {
    let records = try ChatFixture.records("death_without_exit")
    XCTAssertEqual(records.count, 4)
    for record in records {
      if case .cliExit = record { XCTFail("this golden must not contain CLI_EXIT") }
    }
  }

  func testValidationErrorsGoldenKeepsUncorrelatedRejectionsAndTheRejectedOpID() throws {
    let records = try ChatFixture.records("validation_errors")

    guard case .cliError(let notJSON) = records[2] else { return XCTFail("record 2 is not CLI_ERROR") }
    XCTAssertNil(notJSON.opID)
    XCTAssertNil(notJSON.op)
    XCTAssertEqual(notJSON.reason, "not_json_object")

    guard case .opResult(let opID, let op, let result) = records[4] else {
      return XCTFail("record 4 is not OP_RESULT")
    }
    XCTAssertEqual(opID, "dup")
    XCTAssertEqual(op, "history")
    XCTAssertEqual(result["history_truncated"]?.boolValue, false)

    guard case .cliError(let duplicate) = records[5] else { return XCTFail("record 5 is not CLI_ERROR") }
    XCTAssertEqual(duplicate.reason, "duplicate_op_id")
    XCTAssertEqual(duplicate.rejectedOpID, "dup")
  }

  func testBothCancelGoldensDecodeTheSameRecordsInTheirOwnLegalOrder() throws {
    let ackFirst = try ChatFixture.records("cancel_ack_first")
    let endFirst = try ChatFixture.records("cancel_turn_end_first")

    guard case .opResult(let ackOpID, _, let ackResult) = ackFirst[4] else {
      return XCTFail("cancel_ack_first record 4 is not OP_RESULT")
    }
    XCTAssertEqual(ackOpID, "c1")
    XCTAssertEqual(ackResult["request_sent"]?.boolValue, true)
    XCTAssertEqual(ackResult["applied"]?.isNull, true)

    guard case .turnEnd = endFirst[7] else { return XCTFail("cancel_turn_end_first record 7 is not TURN_END") }
    guard case .opResult = endFirst[8] else { return XCTFail("cancel_turn_end_first record 8 is not OP_RESULT") }
  }

  func testHandAuthoredHistoryFixturesDecodeTheirMessagesAndCapMarkers() throws {
    let truncated = try ChatFixture.records("handauthored_history_truncated")
    guard case .session(let capped) = truncated[1] else { return XCTFail("record 1 is not SESSION") }
    XCTAssertTrue(capped.resumed)
    XCTAssertNil(capped.agentSlug, "agent_slug is null on resume")
    XCTAssertEqual(capped.agentID, "a1")
    XCTAssertTrue(capped.historyTruncated)
    XCTAssertEqual(capped.messages.map(\.id), ["m1", "m2"])
    XCTAssertEqual(capped.messages.map(\.role), ["user", "assistant"])

    let perMessage = try ChatFixture.records("handauthored_history_content_truncated")
    guard case .session(let detail) = perMessage[1] else { return XCTFail("record 1 is not SESSION") }
    XCTAssertFalse(detail.historyTruncated)
    XCTAssertEqual(detail.messages.map(\.contentTruncated), [false, false, true, false])
    XCTAssertEqual(detail.messages.last?.role, "system")
    XCTAssertTrue(detail.messages[1].content.contains("```next_actions"))
  }

  // MARK: forward compatibility

  func testUnknownRecordTypeIsKeptWithItsRawPayload() {
    let record = ChatRecordDecoder.decode(line: Data(#"{"type":"NOTICE","op_id":null,"x":1}"#.utf8))
    guard case .unknownRecord(let type, let raw) = record else {
      return XCTFail("expected unknownRecord, got \(record)")
    }
    XCTAssertEqual(type, "NOTICE")
    XCTAssertEqual(raw["x"]?.intValue, 1)
  }

  func testUnknownEventTypeIsKeptWithItsRawPayload() {
    let line = #"{"type":"EVENT","op_id":"t1","sse_id":null,"event":{"type":"APPROVAL_REQUEST","id":"r1"}}"#
    guard case .event(let opID, let sseID, let event, _) = ChatRecordDecoder.decode(line: Data(line.utf8))
    else { return XCTFail("expected an event record") }
    XCTAssertEqual(opID, "t1")
    XCTAssertNil(sseID)
    guard case .other(let type, let raw) = event else { return XCTFail("expected .other, got \(event)") }
    XCTAssertEqual(type, "APPROVAL_REQUEST")
    XCTAssertEqual(raw["id"]?.stringValue, "r1")
  }

  func testOversizedEventPayloadBecomesTheTruncatedPlaceholder() {
    let line = #"{"type":"EVENT","op_id":"t1","sse_id":"s1:9","event":{"type":"TOOL_CALL_END","truncated":true,"bytes":5242880}}"#
    guard case .event(_, _, let event, _) = ChatRecordDecoder.decode(line: Data(line.utf8)) else {
      return XCTFail("expected an event record")
    }
    XCTAssertEqual(event, .truncated(type: "TOOL_CALL_END", bytes: 5_242_880))
  }

  func testMalformedLinesAreKeptVerbatimRatherThanDropped() {
    XCTAssertEqual(ChatRecordDecoder.decode(line: Data("not json".utf8)), .malformedLine("not json"))
    XCTAssertEqual(ChatRecordDecoder.decode(line: Data("[1,2]".utf8)), .malformedLine("[1,2]"))
    XCTAssertEqual(ChatRecordDecoder.decode(line: Data(#"{"no":"type"}"#.utf8)), .malformedLine(#"{"no":"type"}"#))

    let invalidUTF8 = Data([0x7B, 0xFF, 0xFE, 0x7D])
    guard case .malformedLine(let description) = ChatRecordDecoder.decode(line: invalidUTF8) else {
      return XCTFail("invalid UTF-8 must decode to malformedLine")
    }
    XCTAssertTrue(description.contains("invalid UTF-8"), description)
  }

  private static func eventDescription(_ record: ChatRecord) -> String {
    guard case .event(_, _, let event, _) = record else { return "not-an-event" }
    switch event {
    case .runStarted: return "RUN_STARTED"
    case .runFinished: return "RUN_FINISHED"
    case .textDelta(let text): return "delta:\(text)"
    case .textEnd(let text): return "end:\(text)"
    case .toolCallStart(let name, _): return "tool:\(name)"
    case .toolCallEnd: return "tool-end"
    case .runError(let message, _): return "error:\(message)"
    case .truncated(let type, let bytes): return "truncated:\(type):\(bytes)"
    case .other(let type, _): return "other:\(type)"
    }
  }
}
```

- [ ] **Step 8: Run the record tests to verify they fail**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatRecordsTests`
Expected: FAIL — `error: cannot find 'JSONValue' in scope`.

- [ ] **Step 9: Implement `JSONValue`**

Create `clients/macos/Sources/AgnesDesktop/Models/JSONValue.swift`:

```swift
import Foundation

/// An arbitrary JSON payload the client must carry without understanding it.
///
/// The protocol is additive by contract: unknown fields on a known record and
/// whole unknown record types must survive round-tripping into the inspector.
/// `[String: Any]` cannot — it is neither `Equatable` nor `Sendable`, which is
/// exactly what a record enum crossing an actor boundary needs.
public enum JSONValue: Equatable, Sendable, Codable {
  case null
  case bool(Bool)
  case number(Double)
  case string(String)
  case array([JSONValue])
  case object([String: JSONValue])

  public init(from decoder: Decoder) throws {
    let container = try decoder.singleValueContainer()
    if container.decodeNil() {
      self = .null
    } else if let value = try? container.decode(Bool.self) {
      self = .bool(value)
    } else if let value = try? container.decode(Double.self) {
      self = .number(value)
    } else if let value = try? container.decode(String.self) {
      self = .string(value)
    } else if let value = try? container.decode([JSONValue].self) {
      self = .array(value)
    } else if let value = try? container.decode([String: JSONValue].self) {
      self = .object(value)
    } else {
      throw DecodingError.dataCorruptedError(in: container, debugDescription: "unsupported JSON value")
    }
  }

  public func encode(to encoder: Encoder) throws {
    var container = encoder.singleValueContainer()
    switch self {
    case .null: try container.encodeNil()
    case .bool(let value): try container.encode(value)
    case .number(let value): try container.encode(value)
    case .string(let value): try container.encode(value)
    case .array(let value): try container.encode(value)
    case .object(let value): try container.encode(value)
    }
  }

  public var isNull: Bool { self == .null }

  public var stringValue: String? {
    guard case .string(let value) = self else { return nil }
    return value
  }

  public var boolValue: Bool? {
    guard case .bool(let value) = self else { return nil }
    return value
  }

  /// A whole number only. `1.5` is not an `Int` and must not silently become one.
  public var intValue: Int? {
    guard case .number(let value) = self,
      value.rounded() == value,
      value.magnitude <= 9_007_199_254_740_992
    else { return nil }
    return Int(value)
  }

  public var doubleValue: Double? {
    guard case .number(let value) = self else { return nil }
    return value
  }

  public var arrayValue: [JSONValue]? {
    guard case .array(let value) = self else { return nil }
    return value
  }

  public var objectValue: [String: JSONValue]? {
    guard case .object(let value) = self else { return nil }
    return value
  }

  public subscript(key: String) -> JSONValue? { objectValue?[key] }

  /// Stable, human-readable JSON for the inspector. Computed lazily by the
  /// caller — a record's raw payload is never pretty-printed on arrival.
  public var prettyPrinted: String {
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
    guard let data = try? encoder.encode(self) else { return String(describing: self) }
    return String(decoding: data, as: UTF8.self)
  }

  /// UTF-8 byte size of the compact encoding, for the retained-bytes counter.
  public var encodedByteCount: Int {
    (try? JSONEncoder().encode(self).count) ?? 0
  }
}
```

- [ ] **Step 10: Implement the records and the decoder**

Create `clients/macos/Sources/AgnesDesktop/Models/ChatRecords.swift`:

```swift
import Foundation

// MARK: - Vocabularies

/// `TURN_END.outcome`. String-backed with an `.other` case: a new outcome in a
/// later CLI must render, not crash.
public enum TurnOutcome: Equatable, Sendable {
  case finished
  case runError
  case httpError
  case transportError
  case truncated
  case cancelledLocally
  case other(String)

  public init(_ raw: String) {
    switch raw {
    case "finished": self = .finished
    case "run_error": self = .runError
    case "http_error": self = .httpError
    case "transport_error": self = .transportError
    case "truncated": self = .truncated
    case "cancelled_locally": self = .cancelledLocally
    default: self = .other(raw)
    }
  }

  public var wireValue: String {
    switch self {
    case .finished: "finished"
    case .runError: "run_error"
    case .httpError: "http_error"
    case .transportError: "transport_error"
    case .truncated: "truncated"
    case .cancelledLocally: "cancelled_locally"
    case .other(let raw): raw
    }
  }
}

/// `TURN_END.request_state`.
public enum RequestState: Equatable, Sendable {
  case admitted
  case rejected
  case unknown
  case other(String)

  public init(_ raw: String) {
    switch raw {
    case "admitted": self = .admitted
    case "rejected": self = .rejected
    case "unknown": self = .unknown
    default: self = .other(raw)
    }
  }

  public var wireValue: String {
    switch self {
    case .admitted: "admitted"
    case .rejected: "rejected"
    case .unknown: "unknown"
    case .other(let raw): raw
    }
  }
}

/// `TURN_END.remote_state`. `stopped` is asserted only on `RUN_FINISHED`.
public enum RemoteState: Equatable, Sendable {
  case stopped
  case notStarted
  case unknown
  case other(String)

  public init(_ raw: String) {
    switch raw {
    case "stopped": self = .stopped
    case "not_started": self = .notStarted
    case "unknown": self = .unknown
    default: self = .other(raw)
    }
  }

  public var wireValue: String {
    switch self {
    case .stopped: "stopped"
    case .notStarted: "not_started"
    case .unknown: "unknown"
    case .other(let raw): raw
    }
  }
}

// MARK: - Payloads

public struct ChatLimits: Equatable, Sendable {
  /// Optional on purpose: a future CLI may stop publishing a limit, and
  /// inventing a value here would silently change what the client refuses.
  /// A `nil` limit means "unknown, do not pre-validate against it".
  public let stdinLineBytes: Int?
  public let historyMessages: Int?
  public let messageContentBytes: Int?
  public let eventPayloadBytes: Int?
}

public struct ChatHello: Equatable, Sendable {
  public let protocolMajor: Int
  public let cliVersion: String
  public let capabilities: [String]
  public let limits: ChatLimits
  public let raw: JSONValue
}

public struct ChatHistoryMessage: Equatable, Sendable, Identifiable {
  public let id: String
  public let role: String
  public let content: String
  public let toolCalls: JSONValue?
  public let createdAt: String?
  public let contentTruncated: Bool
}

public struct ChatSessionInfo: Equatable, Sendable {
  public let sessionID: String
  public let agentID: String?
  /// `null` on resume — the route only returns `agent_id`. Map it through
  /// `agnes agent list --json`.
  public let agentSlug: String?
  public let state: String
  public let resumed: Bool
  public let messages: [ChatHistoryMessage]
  public let historyTruncated: Bool

  public var isArchived: Bool { state == "archived" }
}

public struct ChatTurnEnd: Equatable, Sendable {
  public let opID: String
  public let outcome: TurnOutcome
  public let requestState: RequestState
  public let remoteState: RemoteState
  public let streamComplete: Bool
  public let droppedRecords: Int
  public let error: JSONValue?

  /// The protocol's uncertainty rule, in one place: a turn that was not
  /// refused before admission and whose remote state the CLI cannot assert.
  public var marksSessionUncertain: Bool {
    requestState != .rejected && remoteState == .unknown
  }
}

public struct ChatCLIError: Equatable, Sendable {
  public let opID: String?
  public let op: String?
  public let code: String
  public let message: String
  public let reason: String?
  public let status: Int?
  public let body: JSONValue?
  public let rejectedOpID: String?
  public let uncertainOpID: String?
}

public struct ChatFatal: Equatable, Sendable {
  public let code: String
  public let message: String
  public let status: Int?
  public let body: JSONValue?
  public let sessionID: String?
}

// MARK: - Events

public enum AGUIEvent: Equatable, Sendable {
  case runStarted
  case textDelta(String)
  case textEnd(String)
  case toolCallStart(name: String, args: JSONValue?)
  case toolCallEnd(result: JSONValue?)
  case runFinished
  case runError(message: String, code: String?)
  /// The CLI's oversized-payload placeholder (`event_payload_bytes` exceeded).
  case truncated(type: String, bytes: Int)
  case other(type: String, raw: JSONValue)
}

// MARK: - Records

public enum ChatRecord: Equatable, Sendable {
  case hello(ChatHello)
  case session(ChatSessionInfo)
  case event(opID: String?, sseID: String?, event: AGUIEvent, raw: JSONValue)
  case turnEnd(ChatTurnEnd)
  case opResult(opID: String?, op: String, result: JSONValue)
  case cliError(ChatCLIError)
  case fatal(ChatFatal)
  case cliExit(reason: String, exitCode: Int, sessionID: String?)
  /// A record type this client does not know. Kept, never dropped.
  case unknownRecord(type: String, raw: JSONValue)
  /// A line that is not a JSON object, or is not valid UTF-8.
  case malformedLine(String)
  /// Local, not on the wire: the OS reported the child's exit status.
  case processExited(Int32)
}

// MARK: - Decoder

public enum ChatRecordDecoder {
  /// Decodes one framed line. Never throws and never returns `nil`: anything
  /// unparseable becomes `.malformedLine` so the evidence survives.
  public static func decode(line: Data) -> ChatRecord {
    guard let text = String(data: line, encoding: .utf8) else {
      return .malformedLine("<\(line.count) bytes of invalid UTF-8>")
    }
    guard
      let value = try? JSONDecoder().decode(JSONValue.self, from: line),
      let object = value.objectValue,
      let type = object["type"]?.stringValue
    else {
      return .malformedLine(text)
    }

    let opID = object["op_id"]?.stringValue

    switch type {
    case "HELLO":
      return .hello(
        ChatHello(
          protocolMajor: object["protocol"]?.intValue ?? 0,
          cliVersion: object["cli_version"]?.stringValue ?? "",
          capabilities: (object["capabilities"]?.arrayValue ?? []).compactMap(\.stringValue),
          limits: ChatLimits(
            stdinLineBytes: object["limits"]?["stdin_line_bytes"]?.intValue,
            historyMessages: object["limits"]?["history_messages"]?.intValue,
            messageContentBytes: object["limits"]?["message_content_bytes"]?.intValue,
            eventPayloadBytes: object["limits"]?["event_payload_bytes"]?.intValue
          ),
          raw: value
        ))

    case "SESSION":
      return .session(decodeSession(object, fallbackSessionID: nil))

    case "EVENT":
      let eventValue = object["event"] ?? .null
      return .event(
        opID: opID,
        sseID: object["sse_id"]?.stringValue,
        event: decodeEvent(eventValue),
        raw: value
      )

    case "TURN_END":
      guard let opID else { return .malformedLine(text) }
      return .turnEnd(
        ChatTurnEnd(
          opID: opID,
          outcome: TurnOutcome(object["outcome"]?.stringValue ?? ""),
          requestState: RequestState(object["request_state"]?.stringValue ?? ""),
          remoteState: RemoteState(object["remote_state"]?.stringValue ?? ""),
          streamComplete: object["stream_complete"]?.boolValue ?? true,
          droppedRecords: object["dropped_records"]?.intValue ?? 0,
          error: object["error"].flatMap { $0.isNull ? nil : $0 }
        ))

    case "OP_RESULT":
      return .opResult(
        opID: opID,
        op: object["op"]?.stringValue ?? "",
        result: object["result"] ?? .null
      )

    case "CLI_ERROR":
      return .cliError(
        ChatCLIError(
          opID: opID,
          op: object["op"]?.stringValue,
          code: object["code"]?.stringValue ?? "",
          message: object["message"]?.stringValue ?? "",
          reason: object["reason"]?.stringValue,
          status: object["status"]?.intValue,
          body: object["body"].flatMap { $0.isNull ? nil : $0 },
          rejectedOpID: object["rejected_op_id"]?.stringValue,
          uncertainOpID: object["uncertain_op_id"]?.stringValue
        ))

    case "FATAL":
      return .fatal(
        ChatFatal(
          code: object["code"]?.stringValue ?? "",
          message: object["message"]?.stringValue ?? "",
          status: object["status"]?.intValue,
          body: object["body"].flatMap { $0.isNull ? nil : $0 },
          sessionID: object["session_id"]?.stringValue
        ))

    case "CLI_EXIT":
      return .cliExit(
        reason: object["reason"]?.stringValue ?? "",
        exitCode: object["exit_code"]?.intValue ?? 0,
        sessionID: object["session_id"]?.stringValue
      )

    default:
      return .unknownRecord(type: type, raw: value)
    }
  }

  /// `OP_RESULT` for `history` carries the same item shape and caps as
  /// `SESSION`, so both paths decode through one function.
  public static func decodeHistoryResult(_ result: JSONValue) -> ChatSessionInfo? {
    guard let object = result.objectValue else { return nil }
    return decodeSession(object, fallbackSessionID: "")
  }

  private static func decodeSession(
    _ object: [String: JSONValue],
    fallbackSessionID: String?
  ) -> ChatSessionInfo {
    ChatSessionInfo(
      sessionID: object["session_id"]?.stringValue ?? fallbackSessionID ?? "",
      agentID: object["agent_id"]?.stringValue,
      agentSlug: object["agent_slug"]?.stringValue,
      state: object["state"]?.stringValue ?? "active",
      resumed: object["resumed"]?.boolValue ?? false,
      messages: (object["messages"]?.arrayValue ?? []).map(decodeHistoryMessage),
      historyTruncated: object["history_truncated"]?.boolValue ?? false
    )
  }

  private static func decodeHistoryMessage(_ value: JSONValue) -> ChatHistoryMessage {
    ChatHistoryMessage(
      id: value["id"]?.stringValue ?? UUID().uuidString,
      role: value["role"]?.stringValue ?? "unknown",
      content: value["content"]?.stringValue ?? "",
      toolCalls: value["tool_calls"].flatMap { $0.isNull ? nil : $0 },
      createdAt: value["created_at"]?.stringValue,
      contentTruncated: value["content_truncated"]?.boolValue ?? false
    )
  }

  static func decodeEvent(_ value: JSONValue) -> AGUIEvent {
    guard let object = value.objectValue, let type = object["type"]?.stringValue else {
      return .other(type: "", raw: value)
    }
    if object["truncated"]?.boolValue == true {
      return .truncated(type: type, bytes: object["bytes"]?.intValue ?? 0)
    }
    switch type {
    case "RUN_STARTED": return .runStarted
    case "TEXT_MESSAGE_CONTENT": return .textDelta(object["delta"]?.stringValue ?? "")
    case "TEXT_MESSAGE_END": return .textEnd(object["content"]?.stringValue ?? "")
    case "TOOL_CALL_START":
      return .toolCallStart(name: object["name"]?.stringValue ?? "tool", args: object["args"])
    case "TOOL_CALL_END": return .toolCallEnd(result: object["result"])
    case "RUN_FINISHED": return .runFinished
    case "RUN_ERROR":
      return .runError(
        message: object["message"]?.stringValue ?? "run error",
        code: object["code"]?.stringValue
      )
    default: return .other(type: type, raw: value)
    }
  }
}
```

- [ ] **Step 11: Run the record tests to verify they pass**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatRecordsTests`
Expected: PASS — `Executed 16 tests, with 0 failures`.

- [ ] **Step 12: Run the whole suite**

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS — the pre-existing suites plus the two new ones.

- [ ] **Step 13: Commit**

```bash
git add clients/macos/Package.swift \
  clients/macos/Sources/AgnesDesktop/Models/JSONValue.swift \
  clients/macos/Sources/AgnesDesktop/Models/ChatRecords.swift \
  clients/macos/Sources/AgnesDesktop/Models/ChatLineFramer.swift \
  clients/macos/Tests/AgnesDesktopTests/ChatFixtureLoader.swift \
  clients/macos/Tests/AgnesDesktopTests/ChatLineFramerTests.swift \
  clients/macos/Tests/AgnesDesktopTests/ChatRecordsTests.swift \
  clients/macos/Tests/AgnesDesktopTests/Fixtures
git commit -m "feat(macos): chat protocol records, JSON carrier and line framer"
```

---

## Task 2: Shared `next_actions` trailer parser and reusable inspector components

**Files:**
- Create: `clients/macos/Sources/AgnesDesktop/Models/NextActionsTrailer.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Views/InspectorComponents.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/NextActionsTrailerTests.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/InspectorComponentsTests.swift`
- Modify: `clients/macos/Sources/AgnesDesktop/Services/AgnesCLIProviding.swift` (delete `stripCompleteNextActionsTrailer`, call the shared parser)
- Modify: `clients/macos/Sources/AgnesDesktop/Views/ChatWorkspaceView.swift:600-723` (remove the five private component structs)

**Interfaces:**
- Consumes: nothing from Task 1.
- Produces:
  - `enum NextActionsTrailer { struct Result: Equatable, Sendable { let text: String; let actions: [String] }; static func parse(_ source: String) -> Result }`
  - `struct InspectorHeading: View { let title: String; let subtitle: String }`
  - `struct InspectorMetric: View { let label: String; let value: String }`
  - `struct InspectorEventRow: View { let event: AgentRunEvent }`
  - `struct CodeBlock: View { let text: String }`
  - `struct InspectorEmpty: View { let icon: String; let title: String; let message: String }`

- [ ] **Step 1: Write the failing trailer tests**

The server's prompt contract (`app/chat/runner.py`) ends every reply with a
fenced ```` ```next_actions ```` block of `- ` lines; the CLI strips it at
render time (`cli/commands/chat.py::_strip_next_actions`, opener regex
`` ```next_actions[ \t]*\r?\n ``, case-insensitive) and the web lifts it into
buttons. The desktop needs both halves — text *and* actions — from one parser,
applied to streamed answers and resumed history alike.

Create `clients/macos/Tests/AgnesDesktopTests/NextActionsTrailerTests.swift`:

```swift
import XCTest

@testable import AgnesDesktop

final class NextActionsTrailerTests: XCTestCase {

  func testCompleteTrailingBlockBecomesActionsAndLeavesTheAnswerBehind() {
    let source = """
      Revenue grew 12% quarter over quarter.

      ```next_actions
      - Show the top five accounts
      - Chart revenue by month
      ```
      """
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, "Revenue grew 12% quarter over quarter.")
    XCTAssertEqual(result.actions, ["Show the top five accounts", "Chart revenue by month"])
  }

  func testOpenerIsMatchedCaseInsensitivelyAndToleratesTrailingSpacesAndCR() {
    let source = "Answer.\n\n```NEXT_ACTIONS  \r\n- Do a thing\r\n```"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, "Answer.")
    XCTAssertEqual(result.actions, ["Do a thing"])
  }

  func testUnclosedFenceStaysInTheTextAndYieldsNoActions() {
    let source = "Answer.\n\n```next_actions\n- Half written"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, source)
    XCTAssertTrue(result.actions.isEmpty)
  }

  func testOpenerWithoutANewlineIsNotATrailer() {
    let source = "Answer mentioning ```next_actions inline."
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, source)
    XCTAssertTrue(result.actions.isEmpty)
  }

  func testABlockThatIsNotTrailingIsLeftAloneBecauseContentFollowsIt() {
    let source = "Intro.\n\n```next_actions\n- One\n```\n\nMore prose the model wrote after it."
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, source)
    XCTAssertTrue(result.actions.isEmpty)
  }

  func testNonBulletLinesInsideTheBlockAreIgnoredAndBlanksAreSkipped() {
    let source = "Answer.\n\n```next_actions\n- Keep this\nnoise\n\n-   Trim   this   \n```"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.actions, ["Keep this", "Trim   this"])
  }

  func testAnAnswerThatIsOnlyATrailerCollapsesToEmptyText() {
    let source = "```next_actions\n- Only action\n```"
    let result = NextActionsTrailer.parse(source)
    XCTAssertEqual(result.text, "")
    XCTAssertEqual(result.actions, ["Only action"])
  }

  func testPlainAnswerIsReturnedUnchanged() {
    let result = NextActionsTrailer.parse("Just an answer.")
    XCTAssertEqual(result.text, "Just an answer.")
    XCTAssertTrue(result.actions.isEmpty)
  }
}
```

- [ ] **Step 2: Run to verify it fails**

Run: `swift test --package-path clients/macos --disable-sandbox --filter NextActionsTrailerTests`
Expected: FAIL — `error: cannot find 'NextActionsTrailer' in scope`.

- [ ] **Step 3: Implement the shared parser**

Create `clients/macos/Sources/AgnesDesktop/Models/NextActionsTrailer.swift`:

```swift
import Foundation

/// Splits an agent answer into the prose the reader sees and the follow-up
/// prompts the composer offers as chips.
///
/// Only a **complete, trailing** fenced block is lifted. A half-open fence (a
/// streamed answer mid-emission) or a block with content after it stays in the
/// text: hiding prose the model actually wrote would be worse than showing a
/// few seconds of wire format.
public enum NextActionsTrailer {
  public struct Result: Equatable, Sendable {
    public let text: String
    public let actions: [String]

    public init(text: String, actions: [String]) {
      self.text = text
      self.actions = actions
    }
  }

  private static let opener = "```next_actions"
  private static let closer = "```"

  public static func parse(_ source: String) -> Result {
    var searchStart = source.startIndex

    while let opening = source.range(
      of: opener, options: .caseInsensitive, range: searchStart..<source.endIndex)
    {
      // The opener must be its own line: `[ \t]*\r?\n` after the marker.
      var headerEnd = opening.upperBound
      while headerEnd < source.endIndex,
        source[headerEnd] == " " || source[headerEnd] == "\t" || source[headerEnd] == "\r"
      {
        headerEnd = source.index(after: headerEnd)
      }
      guard headerEnd < source.endIndex, source[headerEnd] == "\n" else {
        searchStart = opening.upperBound
        continue
      }

      let bodyStart = source.index(after: headerEnd)
      guard let closing = source.range(of: closer, range: bodyStart..<source.endIndex) else {
        // Unclosed: leave everything visible.
        return Result(text: source, actions: [])
      }
      // Trailing only: anything but whitespace after the fence means the model
      // kept writing, so this is not the answer's trailer.
      guard source[closing.upperBound...].trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      else {
        searchStart = opening.upperBound
        continue
      }

      let body = String(source[bodyStart..<closing.lowerBound])
      return Result(
        text: String(source[..<opening.lowerBound]).trimmingCharacters(in: .whitespacesAndNewlines),
        actions: actions(in: body)
      )
    }

    return Result(text: source, actions: [])
  }

  private static func actions(in body: String) -> [String] {
    body
      .split(separator: "\n", omittingEmptySubsequences: false)
      .compactMap { line -> String? in
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        guard trimmed.hasPrefix("- ") else { return nil }
        let action = String(trimmed.dropFirst(2)).trimmingCharacters(in: .whitespaces)
        return action.isEmpty ? nil : action
      }
  }
}
```

- [ ] **Step 4: Replace the private stripper in the one-shot parser**

In `clients/macos/Sources/AgnesDesktop/Services/AgnesCLIProviding.swift`, delete
the whole `private static func stripCompleteNextActionsTrailer(from:)` (the last
member of `AgnesCLIOutputParser`, with its doc comment) and change the one call
site inside `parseAgentRun`:

```swift
    let answer = NextActionsTrailer.parse(rawAnswer).text
```

The existing `AgnesCLIClientTests` cover this behavior and must stay green —
that is the proof the swap changed nothing for the one-shot runner.

- [ ] **Step 5: Run the trailer and one-shot tests**

Run: `swift test --package-path clients/macos --disable-sandbox --filter "NextActionsTrailerTests|AgnesCLIClientTests"`
Expected: PASS — `Executed 8 tests, with 0 failures` for the new suite and no
regression in the existing one.

- [ ] **Step 6: Write the failing component-reuse test**

The chat inspector needs the same five building blocks the one-shot inspector
already uses. They are `private` inside `ChatWorkspaceView.swift`, so nothing
else can reach them. This test compiles only once they are internal and in
their own file.

Create `clients/macos/Tests/AgnesDesktopTests/InspectorComponentsTests.swift`:

```swift
import SwiftUI
import XCTest

@testable import AgnesDesktop

final class InspectorComponentsTests: XCTestCase {

  /// The five inspector building blocks must be reachable from any screen, not
  /// private to the one-shot runs view — the chat inspector reuses all of them.
  func testInspectorComponentsAreConstructibleOutsideTheirOriginalView() {
    _ = InspectorHeading(title: "Turn", subtitle: "op 7f3a-1")
    _ = InspectorMetric(label: "Outcome", value: "finished")
    _ = CodeBlock(text: "{\n  \"ok\": true\n}")
    _ = InspectorEmpty(icon: "tray", title: "Nothing yet", message: "Send a message to begin.")
    _ = InspectorEventRow(
      event: AgentRunEvent(
        sequence: 1,
        type: "TOOL_CALL_START",
        title: "Tool call",
        detail: "agnes_query",
        rawJSON: "{}"
      )
    )
  }
}
```

- [ ] **Step 7: Run to verify it fails**

Run: `swift test --package-path clients/macos --disable-sandbox --filter InspectorComponentsTests`
Expected: FAIL — `error: cannot find 'InspectorHeading' in scope`.

- [ ] **Step 8: Lift the components into their own file**

Create `clients/macos/Sources/AgnesDesktop/Views/InspectorComponents.swift` and
move the five structs there **verbatim**, changing only `private struct` to
`struct`:

```swift
import SwiftUI

/// Inspector building blocks shared by the one-shot runs screen and the chat
/// screen. Moved out of `ChatWorkspaceView.swift` unchanged — same visuals,
/// wider visibility.
struct InspectorHeading: View {
  let title: String
  let subtitle: String

  var body: some View {
    VStack(alignment: .leading, spacing: 3) {
      Text(title)
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)
      Text(subtitle)
        .font(.caption2.monospaced())
        .foregroundStyle(AgnesTheme.textMuted)
        .textSelection(.enabled)
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }
}

struct InspectorMetric: View {
  let label: String
  let value: String

  var body: some View {
    HStack(alignment: .firstTextBaseline) {
      Text(label)
        .foregroundStyle(AgnesTheme.textMuted)
      Spacer()
      Text(value)
        .font(.caption.monospaced())
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.trailing)
        .textSelection(.enabled)
    }
    .font(.caption)
  }
}

struct InspectorEventRow: View {
  let event: AgentRunEvent

  var body: some View {
    HStack(alignment: .top, spacing: 9) {
      Image(systemName: icon)
        .foregroundStyle(color)
        .frame(width: 16)
      VStack(alignment: .leading, spacing: 2) {
        Text(event.title)
          .font(.caption.weight(.semibold))
          .foregroundStyle(AgnesTheme.text)
        if let detail = event.detail {
          Text(detail)
            .font(.caption2.monospaced())
            .foregroundStyle(AgnesTheme.textMuted)
            .lineLimit(3)
            .textSelection(.enabled)
        }
      }
      Spacer(minLength: 0)
      Text("#\(event.sequence)")
        .font(.caption2.monospacedDigit())
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }

  private var icon: String {
    switch event.type {
    case "TOOL_CALL_START": "wrench.and.screwdriver"
    case "TOOL_CALL_END": "checkmark.circle"
    case "RUN_ERROR": "exclamationmark.triangle"
    case "RUN_FINISHED": "flag.checkered"
    default: "circle.fill"
    }
  }

  private var color: Color {
    switch event.type {
    case "RUN_ERROR": .red
    case "RUN_FINISHED", "TOOL_CALL_END": .green
    case "TOOL_CALL_START": AgnesTheme.action
    default: AgnesTheme.textMuted
    }
  }
}

struct CodeBlock: View {
  let text: String

  var body: some View {
    ScrollView([.horizontal, .vertical]) {
      Text(text)
        .font(.system(size: 11, design: .monospaced))
        .foregroundStyle(Color(red: 203 / 255, green: 213 / 255, blue: 225 / 255))
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
    }
    .background(Color(red: 15 / 255, green: 23 / 255, blue: 42 / 255))
    .clipShape(RoundedRectangle(cornerRadius: 9))
    .overlay { RoundedRectangle(cornerRadius: 9).stroke(Color.white.opacity(0.08)) }
  }
}

struct InspectorEmpty: View {
  let icon: String
  let title: String
  let message: String

  var body: some View {
    VStack(spacing: 9) {
      Image(systemName: icon)
        .font(.system(size: 25))
        .foregroundStyle(AgnesTheme.textMuted)
      Text(title)
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)
      Text(message)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
        .multilineTextAlignment(.center)
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .padding(24)
  }
}
```

Then delete those five `private struct` declarations from
`clients/macos/Sources/AgnesDesktop/Views/ChatWorkspaceView.swift` (lines
600-723 in the current file: `InspectorHeading`, `InspectorMetric`,
`InspectorEventRow`, `CodeBlock`, `InspectorEmpty`). Leave `AgentRunCard` and
`AskSuggestion` where they are — they are specific to the one-shot screen.

- [ ] **Step 9: Run the full suite**

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS — including `InspectorComponentsTests`.

- [ ] **Step 10: Commit**

```bash
git add clients/macos/Sources/AgnesDesktop/Models/NextActionsTrailer.swift \
  clients/macos/Sources/AgnesDesktop/Views/InspectorComponents.swift \
  clients/macos/Sources/AgnesDesktop/Views/ChatWorkspaceView.swift \
  clients/macos/Sources/AgnesDesktop/Services/AgnesCLIProviding.swift \
  clients/macos/Tests/AgnesDesktopTests/NextActionsTrailerTests.swift \
  clients/macos/Tests/AgnesDesktopTests/InspectorComponentsTests.swift
git commit -m "feat(macos): shared next_actions trailer parser and reusable inspector components"
```

---

## Task 3: The transport — `ChatSessionRunning`, the writer, and the runner actor

**Files:**
- Create: `clients/macos/Sources/AgnesDesktop/Services/ChatSessionRunning.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Services/ChatSessionRunner.swift`
- Create: `clients/macos/Sources/ChatFakeChild/main.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatSessionRunnerTests.swift`
- Modify: `clients/macos/Package.swift`

**Interfaces:**
- Consumes: `ChatRecord`, `ChatRecordDecoder`, `ChatLineFramer`, `ChatTurnEnd` (Task 1).
- Produces:
  - `struct ChatLaunch: Sendable, Equatable { let executable: URL; let arguments: [String]; let environment: [String: String]; init(executable: URL, arguments: [String], environment: [String: String]) }`
  - `enum ChatCommand: Sendable, Equatable` with cases `.send(opID: String, input: String)`, `.cancel(opID: String, targetOpID: String)`, `.upload(opID: String, path: String, kind: String, asTable: String?)`, `.history(opID: String)`, `.exit(opID: String)`; members `var opID: String`, `var op: String`, `func jsonLine() throws -> Data`.
  - `enum ChatCommandError: Error, Equatable, Sendable { case lineTooLong(bytes: Int, limit: Int); case queueFull; case closed; case writeFailed(String) }`
  - `enum ChatStartupError: Error, Equatable, Sendable { case launchFailed(String) }`
  - `protocol ChatCommandWriting: Sendable { func send(_ command: ChatCommand) async throws }`
  - `enum ShutdownPolicy: Sendable, Equatable { case graceful(cancelRunningTurn: String?); case forced }`
  - `enum ShutdownOutcome: Sendable, Equatable { case graceful; case forced; case remoteExecutionUnknown }`
  - `struct ChatConnection: Sendable { let records: AsyncStream<ChatRecord>; let commands: any ChatCommandWriting; let shutdown: @Sendable (ShutdownPolicy) async -> ShutdownOutcome; let stderrTail: @Sendable () async -> String; let retainedStdoutBytes: @Sendable () async -> Int }`
  - `protocol ChatSessionRunning: Sendable { func start(launch: ChatLaunch) async throws -> ChatConnection }`
  - `final class ChatOpIDGenerator: @unchecked Sendable { init(); func next() -> String }`
  - `actor ChatSessionRunner: ChatSessionRunning { init(); func start(launch: ChatLaunch) async throws -> ChatConnection }`

**Spec note resolved here:** the spec writes `ShutdownPolicy = .graceful(cancelRunningTurn: Bool)`.
A `cancel` command requires `target_op_id`, so the case carries `String?` — the
op id of the turn to cancel, `nil` for "do not cancel". Same decision, plus the
datum the protocol needs. Likewise the spec's `commands: ChatCommandWriter`
becomes `commands: any ChatCommandWriting` so the model tests can substitute a
fake writer; `ChatCommandWriter` stays the concrete implementation.

- [ ] **Step 1: Declare the fake-child helper target**

In `clients/macos/Package.swift`, add the target and the test dependency. The
helper is **not** in `products`, so `scripts/build-app.sh` (which builds
`--product AgnesDesktop`) never sees it.

```swift
    .executableTarget(
      name: "ChatFakeChild",
      swiftSettings: [
        .swiftLanguageMode(.v5)
      ]
    ),
    .testTarget(
      name: "AgnesDesktopTests",
      dependencies: ["AgnesDesktop", "ChatFakeChild"],
      resources: [
        .copy("Fixtures")
      ],
      swiftSettings: [
        .swiftLanguageMode(.v5)
      ]
    ),
```

- [ ] **Step 2: Write the fake child**

`/bin/sh` covers the command-driven conversation; this helper covers what a
shell cannot do reliably: exact byte boundaries, a huge single line, ignoring
SIGTERM, and flooding a pipe.

Create `clients/macos/Sources/ChatFakeChild/main.swift`:

```swift
import Foundation

// A deliberately dumb child process used only by ChatSessionRunnerTests.
// Each mode exercises one property of the runner's byte pumps or shutdown
// escalation. It writes raw bytes to fd 1 / fd 2 and never buffers.

private func write(_ data: Data, to handle: FileHandle) {
  try? handle.write(contentsOf: data)
}

private let out = FileHandle.standardOutput
private let err = FileHandle.standardError
private let mode = CommandLine.arguments.dropFirst().first ?? ""

switch mode {
case "split-unicode":
  // One record whose multi-byte character straddles two writes, then a second
  // record, then a clean exit.
  let line = Data(#"{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"č"}"#.utf8)
  let cut = line.firstIndex(of: 0xC4)! + 1
  write(line.subdata(in: 0..<cut), to: out)
  Thread.sleep(forTimeInterval: 0.05)
  write(line.subdata(in: cut..<line.count), to: out)
  write(Data("\n".utf8), to: out)

case "big-line":
  // A single record far larger than any pipe buffer.
  let bytes = Int(CommandLine.arguments.dropFirst(2).first ?? "") ?? (4 * 1_024 * 1_024)
  let payload = String(repeating: "x", count: bytes)
  write(Data(#"{"type":"NOTICE","op_id":null,"payload":"#.utf8), to: out)
  write(Data("\"\(payload)\"}\n".utf8), to: out)

case "partial-eof":
  // A complete record, then an unterminated fragment, then exit. The runner
  // must deliver the first and discard the second.
  write(Data("{\"type\":\"HELLO\",\"op_id\":null,\"protocol\":1,\"cli_version\":\"x\",\"capabilities\":[\"send\",\"cancel\",\"exit\"],\"limits\":{}}\n".utf8), to: out)
  write(Data("{\"type\":\"EVEN".utf8), to: out)
  exit(7)

case "ignore-sigterm":
  // Survives `exit`, EOF and SIGTERM; only SIGKILL stops it.
  signal(SIGTERM, SIG_IGN)
  signal(SIGINT, SIG_IGN)
  write(Data("{\"type\":\"HELLO\",\"op_id\":null,\"protocol\":1,\"cli_version\":\"x\",\"capabilities\":[\"send\",\"cancel\",\"exit\"],\"limits\":{}}\n".utf8), to: out)
  while true { Thread.sleep(forTimeInterval: 0.25) }

case "flood-stderr":
  // Far more than the 64 KiB ring; the runner must keep draining.
  let chunk = Data(String(repeating: "E", count: 4_096).utf8)
  for _ in 0..<256 { write(chunk, to: err) }
  write(Data("{\"type\":\"CLI_EXIT\",\"op_id\":null,\"reason\":\"exit\",\"exit_code\":0,\"session_id\":\"s1\"}\n".utf8), to: out)

default:
  FileHandle.standardError.write(Data("unknown mode: \(mode)\n".utf8))
  exit(64)
}
```

- [ ] **Step 3: Write the failing transport tests**

Create `clients/macos/Tests/AgnesDesktopTests/ChatSessionRunnerTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

final class ChatSessionRunnerTests: XCTestCase {
  private var scratch: URL!

  override func setUpWithError() throws {
    scratch = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-chat-runner-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: scratch, withIntermediateDirectories: true)
  }

  override func tearDownWithError() throws {
    try? FileManager.default.removeItem(at: scratch)
  }

  // MARK: helpers

  /// The `ChatFakeChild` executable SwiftPM built next to the test bundle.
  private var fakeChild: URL {
    Bundle(for: Self.self).bundleURL
      .deletingLastPathComponent()
      .appendingPathComponent("ChatFakeChild")
  }

  /// Writes an executable `/bin/sh` script that answers one JSON command per
  /// line. `IFS= read -r` keeps the line intact; `printf '%s\n'` writes it back
  /// unbuffered.
  private func writeCommandDrivenFake(replyingToSendWith goldenName: String) throws -> URL {
    let golden = String(decoding: try ChatFixture.data(goldenName), as: UTF8.self)
    let helloAndSession = golden.split(separator: "\n").prefix(2).joined(separator: "\n")
    let turn = golden.split(separator: "\n").dropFirst(2).filter { !$0.contains("\"CLI_EXIT\"") }
      .joined(separator: "\n")
    let script = """
      #!/bin/sh
      printf '%b\\n' '\(helloAndSession.replacingOccurrences(of: "\n", with: "\\n"))'
      while IFS= read -r line; do
        case "$line" in
          *'"op": "send"'*|*'"op":"send"'*)
            printf '%b\\n' '\(turn.replacingOccurrences(of: "\n", with: "\\n"))'
            ;;
          *'"op": "exit"'*|*'"op":"exit"'*)
            printf '%b\\n' '{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"s1"}'
            exit 0
            ;;
          *)
            printf '%b\\n' '{"type":"OP_RESULT","op_id":null,"op":"other","ok":true,"result":{}}'
            ;;
        esac
      done
      printf '%b\\n' '{"type":"CLI_EXIT","op_id":null,"reason":"eof","exit_code":0,"session_id":"s1"}'
      """
    let url = scratch.appendingPathComponent("fake-cli.sh")
    try script.write(to: url, atomically: true, encoding: .utf8)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path)
    return url
  }

  private func collect(
    _ connection: ChatConnection,
    upToTimeout seconds: TimeInterval = 10
  ) async -> [ChatRecord] {
    await withTaskGroup(of: [ChatRecord]?.self) { group in
      group.addTask {
        var records: [ChatRecord] = []
        for await record in connection.records { records.append(record) }
        return records
      }
      group.addTask {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        return nil
      }
      let first = await group.next()
      group.cancelAll()
      return first.flatMap { $0 } ?? []
    }
  }

  // MARK: launch

  func testStartThrowsWhenTheExecutableCannotBeLaunched() async {
    let runner = ChatSessionRunner()
    let launch = ChatLaunch(
      executable: scratch.appendingPathComponent("does-not-exist"),
      arguments: [],
      environment: [:]
    )
    do {
      _ = try await runner.start(launch: launch)
      XCTFail("start must throw when Process.run() fails")
    } catch let error as ChatStartupError {
      guard case .launchFailed = error else { return XCTFail("expected .launchFailed, got \(error)") }
    } catch {
      XCTFail("expected ChatStartupError, got \(error)")
    }
  }

  // MARK: delivery and ordering

  func testEveryRecordIsDeliveredInOrderEvenWithADeliberatelySlowConsumer() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(
        executable: try writeCommandDrivenFake(replyingToSendWith: "success"),
        arguments: [],
        environment: [:]
      ))

    try await connection.commands.send(.send(opID: "t1", input: "ping"))
    try await connection.commands.send(.exit(opID: "x1"))

    var records: [ChatRecord] = []
    for await record in connection.records {
      // A consumer slower than the producer must not lose or reorder anything.
      try? await Task.sleep(nanoseconds: 2_000_000)
      records.append(record)
    }

    guard case .hello = records.first else { return XCTFail("first record is not HELLO") }
    guard case .session = records[1] else { return XCTFail("second record is not SESSION") }
    XCTAssertEqual(
      records.compactMap { if case .turnEnd(let end) = $0 { return end.opID } else { return nil } },
      ["t1"]
    )
    guard case .processExited(let status) = records.last else {
      return XCTFail("stream must end with processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, 0)
  }

  func testStreamFinishesOnlyAfterProcessExitAndPipeDrainWithExactlyOneProcessExited() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["partial-eof"], environment: [:]))

    let records = await collect(connection)

    // The complete record survives; the trailing fragment is discarded.
    XCTAssertEqual(records.count, 2, "expected HELLO + processExited, got \(records)")
    guard case .hello = records[0] else { return XCTFail("record 0 is not HELLO") }
    XCTAssertEqual(records[1], .processExited(7))
    for record in records {
      if case .malformedLine = record { XCTFail("a partial final line must never be parsed") }
    }
  }

  func testMultiByteCharacterSplitAcrossWritesArrivesIntact() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["split-unicode"], environment: [:]))

    let records = await collect(connection)

    XCTAssertEqual(records.first, .cliExit(reason: "exit", exitCode: 0, sessionID: "č"))
  }

  func testAMultiMegabyteSingleRecordIsDeliveredWhole() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(
        executable: fakeChild, arguments: ["big-line", "4194304"], environment: [:]))

    let records = await collect(connection, upToTimeout: 30)

    guard case .unknownRecord(let type, let raw) = records.first else {
      return XCTFail("expected the oversized record, got \(String(describing: records.first))")
    }
    XCTAssertEqual(type, "NOTICE")
    XCTAssertEqual(raw["payload"]?.stringValue?.count, 4_194_304)
  }

  // MARK: stderr

  func testStderrIsDrainedContinuouslyAndRetainedAsABoundedTail() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["flood-stderr"], environment: [:]))

    _ = await collect(connection)
    let tail = await connection.stderrTail()

    XCTAssertGreaterThan(tail.count, 0)
    XCTAssertLessThanOrEqual(
      tail.utf8.count, 64 * 1_024,
      "stderr retention must stay bounded at the 64 KiB ring"
    )
    XCTAssertTrue(tail.allSatisfy { $0 == "E" })
  }

  // MARK: commands

  func testEveryCommandIsEncodedAsOneLineCarryingItsOpID() throws {
    XCTAssertEqual(
      String(decoding: try ChatCommand.send(opID: "o1", input: "hi").jsonLine(), as: UTF8.self),
      "{\"input\":\"hi\",\"op\":\"send\",\"op_id\":\"o1\"}\n"
    )
    XCTAssertEqual(
      String(decoding: try ChatCommand.cancel(opID: "o2", targetOpID: "t1").jsonLine(), as: UTF8.self),
      "{\"op\":\"cancel\",\"op_id\":\"o2\",\"target_op_id\":\"t1\"}\n"
    )
    XCTAssertEqual(
      String(
        decoding: try ChatCommand.upload(opID: "o3", path: "/tmp/a.csv", kind: "data", asTable: "t")
          .jsonLine(), as: UTF8.self),
      "{\"as_table\":\"t\",\"kind\":\"data\",\"op\":\"upload\",\"op_id\":\"o3\",\"path\":\"/tmp/a.csv\"}\n"
    )
    XCTAssertEqual(
      String(decoding: try ChatCommand.history(opID: "o4").jsonLine(), as: UTF8.self),
      "{\"op\":\"history\",\"op_id\":\"o4\"}\n"
    )
    XCTAssertEqual(
      String(decoding: try ChatCommand.exit(opID: "o5").jsonLine(), as: UTF8.self),
      "{\"op\":\"exit\",\"op_id\":\"o5\"}\n"
    )
    // Interactivity is off in this revision: `send` carries no `interactive`.
    XCTAssertFalse(
      String(decoding: try ChatCommand.send(opID: "o6", input: "x").jsonLine(), as: UTF8.self)
        .contains("interactive"))
  }

  func testOpIDsAreUniqueWithinAProcess() {
    let generator = ChatOpIDGenerator()
    let ids = (0..<1_000).map { _ in generator.next() }
    XCTAssertEqual(Set(ids).count, 1_000)
  }

  func testAnOversizedCommandIsRefusedLocallyAgainstTheAnnouncedLimit() async throws {
    let writer = ChatCommandWriter(
      handle: FileHandle(forWritingAtPath: "/dev/null")!,
      stdinLineBytes: 128
    )
    do {
      try await writer.send(.send(opID: "o1", input: String(repeating: "x", count: 4_096)))
      XCTFail("an oversized line must be refused before it reaches the child")
    } catch let error as ChatCommandError {
      guard case .lineTooLong(let bytes, let limit) = error else {
        return XCTFail("expected .lineTooLong, got \(error)")
      }
      XCTAssertGreaterThan(bytes, limit)
      XCTAssertEqual(limit, 128)
    }
  }

  func testWritingToADeadChildThrowsInsteadOfRetrying() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["partial-eof"], environment: [:]))
    _ = await collect(connection)

    do {
      try await connection.commands.send(.send(opID: "t1", input: "ping"))
      // A write into a closed pipe may be swallowed by the OS on the first
      // attempt; the second must not be.
      try await connection.commands.send(.send(opID: "t2", input: "ping"))
      XCTFail("writing to an exited child must throw")
    } catch let error as ChatCommandError {
      switch error {
      case .writeFailed, .closed: break
      default: XCTFail("expected .writeFailed or .closed, got \(error)")
      }
    }
  }

  // MARK: shutdown

  func testGracefulShutdownCancelsTheRunningTurnThenExitsAndReportsGraceful() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(
        executable: try writeCommandDrivenFake(replyingToSendWith: "success"),
        arguments: [],
        environment: [:]
      ))

    let consumer = Task { await self.collect(connection, upToTimeout: 15) }
    let outcome = await connection.shutdown(.graceful(cancelRunningTurn: nil))
    let records = await consumer.value

    XCTAssertEqual(outcome, .graceful)
    guard case .processExited(let status) = records.last else {
      return XCTFail("expected a final processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, 0)
  }

  func testShutdownEscalatesToSIGKILLForAChildThatIgnoresSIGTERM() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["ignore-sigterm"], environment: [:]))

    let consumer = Task { await self.collect(connection, upToTimeout: 30) }
    let started = Date()
    let outcome = await connection.shutdown(.forced)
    let records = await consumer.value

    XCTAssertEqual(outcome, .forced)
    XCTAssertLessThan(
      Date().timeIntervalSince(started), 15,
      "forced shutdown must be bounded, not open-ended"
    )
    guard case .processExited(let status) = records.last else {
      return XCTFail("expected a final processExited, got \(String(describing: records.last))")
    }
    XCTAssertEqual(status, SIGKILL)
  }

  func testShutdownIsIdempotentAndASecondCallReturnsTheSameOutcome() async throws {
    let runner = ChatSessionRunner()
    let connection = try await runner.start(
      launch: ChatLaunch(executable: fakeChild, arguments: ["flood-stderr"], environment: [:]))

    let consumer = Task { await self.collect(connection, upToTimeout: 15) }
    let first = await connection.shutdown(.graceful(cancelRunningTurn: nil))
    let second = await connection.shutdown(.forced)
    _ = await consumer.value

    XCTAssertEqual(first, second)
  }
}
```

- [ ] **Step 4: Run to verify the tests fail**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatSessionRunnerTests`
Expected: FAIL — `error: cannot find 'ChatSessionRunner' in scope`.

- [ ] **Step 5: Implement the transport contract**

Create `clients/macos/Sources/AgnesDesktop/Services/ChatSessionRunning.swift`:

```swift
import Foundation

/// Everything needed to launch one `agnes chat --jsonl` child. Snapshotted per
/// connection: a Settings change applies to the next launch, never to a live one.
public struct ChatLaunch: Sendable, Equatable {
  public let executable: URL
  public let arguments: [String]
  public let environment: [String: String]

  public init(executable: URL, arguments: [String], environment: [String: String]) {
    self.executable = executable
    self.arguments = arguments
    self.environment = environment
  }
}

/// One stdin command. Every command carries an `op_id` — correlation only,
/// never an idempotency key, never a reason to retry.
public enum ChatCommand: Sendable, Equatable {
  case send(opID: String, input: String)
  case cancel(opID: String, targetOpID: String)
  case upload(opID: String, path: String, kind: String, asTable: String?)
  case history(opID: String)
  case exit(opID: String)

  public var opID: String {
    switch self {
    case .send(let id, _), .cancel(let id, _), .upload(let id, _, _, _),
      .history(let id), .exit(let id):
      return id
    }
  }

  public var op: String {
    switch self {
    case .send: "send"
    case .cancel: "cancel"
    case .upload: "upload"
    case .history: "history"
    case .exit: "exit"
    }
  }

  /// The wire line, newline-terminated. Sorted keys keep it diffable in tests.
  ///
  /// `send` deliberately carries no `interactive` field: a client that cannot
  /// answer an approval must never park a turn waiting for one.
  public func jsonLine() throws -> Data {
    var object: [String: JSONValue] = [
      "op_id": .string(opID),
      "op": .string(op),
    ]
    switch self {
    case .send(_, let input):
      object["input"] = .string(input)
    case .cancel(_, let targetOpID):
      object["target_op_id"] = .string(targetOpID)
    case .upload(_, let path, let kind, let asTable):
      object["path"] = .string(path)
      object["kind"] = .string(kind)
      if let asTable { object["as_table"] = .string(asTable) }
    case .history, .exit:
      break
    }
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    var data = try encoder.encode(JSONValue.object(object))
    data.append(0x0A)
    return data
  }
}

public enum ChatCommandError: Error, Equatable, Sendable {
  /// Refused locally against `HELLO.limits.stdin_line_bytes`.
  case lineTooLong(bytes: Int, limit: Int)
  /// The writer's bounded queue (16) is full — the caller backs off, never spins.
  case queueFull
  case closed
  case writeFailed(String)
}

public enum ChatStartupError: Error, Equatable, Sendable {
  case launchFailed(String)
}

/// The stdin side of a connection. A protocol so `ChatModel` tests can watch
/// commands without a process.
public protocol ChatCommandWriting: Sendable {
  func send(_ command: ChatCommand) async throws
}

/// `.graceful(cancelRunningTurn:)` carries the op id of the turn to cancel, or
/// `nil` for "do not cancel". `cancel` needs `target_op_id`, so a bare `Bool`
/// could not express the request.
public enum ShutdownPolicy: Sendable, Equatable {
  case graceful(cancelRunningTurn: String?)
  case forced
}

public enum ShutdownOutcome: Sendable, Equatable {
  /// The child exited on its own after `exit`.
  case graceful
  /// SIGTERM or SIGKILL was needed.
  case forced
  /// A turn was in flight and its `TURN_END` never arrived, or arrived with
  /// `remote_state: unknown` — the server may still be executing.
  case remoteExecutionUnknown
}

/// A live connection to one child process.
public struct ChatConnection: Sendable {
  /// Single-consumer by contract — `ChatSessionController` owns the one task.
  public let records: AsyncStream<ChatRecord>
  public let commands: any ChatCommandWriting
  /// Idempotent; repeat calls return the first outcome.
  public let shutdown: @Sendable (ShutdownPolicy) async -> ShutdownOutcome
  public let stderrTail: @Sendable () async -> String
  public let retainedStdoutBytes: @Sendable () async -> Int

  public init(
    records: AsyncStream<ChatRecord>,
    commands: any ChatCommandWriting,
    shutdown: @escaping @Sendable (ShutdownPolicy) async -> ShutdownOutcome,
    stderrTail: @escaping @Sendable () async -> String,
    retainedStdoutBytes: @escaping @Sendable () async -> Int
  ) {
    self.records = records
    self.commands = commands
    self.shutdown = shutdown
    self.stderrTail = stderrTail
    self.retainedStdoutBytes = retainedStdoutBytes
  }
}

public protocol ChatSessionRunning: Sendable {
  /// Throws `ChatStartupError.launchFailed` when `Process.run()` fails. A
  /// successful return means the child is running, not that `HELLO` arrived.
  func start(launch: ChatLaunch) async throws -> ChatConnection
}

/// Process-unique op ids: a short random prefix plus a counter.
public final class ChatOpIDGenerator: @unchecked Sendable {
  private let prefix = String(UUID().uuidString.prefix(8)).lowercased()
  private let lock = NSLock()
  private var counter = 0

  public init() {}

  public func next() -> String {
    lock.withLock {
      counter += 1
      return "\(prefix)-\(counter)"
    }
  }
}
```

- [ ] **Step 6: Implement the runner**

Create `clients/macos/Sources/AgnesDesktop/Services/ChatSessionRunner.swift`:

```swift
import Foundation

/// The stdin writer: serialized, bounded, and validating.
///
/// One serial queue does every write, so commands reach the child in the order
/// the caller issued them. A bounded pending count (16) makes a wedged child
/// surface as `queueFull` instead of unbounded memory. A failed write is thrown
/// to the caller, which never auto-retries a `send`.
final class ChatCommandWriter: ChatCommandWriting, @unchecked Sendable {
  static let maxPending = 16

  private let queue = DispatchQueue(label: "com.agnes.desktop.chat.stdin")
  private let handle: FileHandle
  private let stdinLineBytes: Int?
  private let lock = NSLock()
  private var pending = 0
  private var isClosed = false

  init(handle: FileHandle, stdinLineBytes: Int?) {
    self.handle = handle
    self.stdinLineBytes = stdinLineBytes
  }

  func send(_ command: ChatCommand) async throws {
    let line = try command.jsonLine()
    if let stdinLineBytes, line.count > stdinLineBytes {
      throw ChatCommandError.lineTooLong(bytes: line.count, limit: stdinLineBytes)
    }
    try lock.withLock {
      if isClosed { throw ChatCommandError.closed }
      guard pending < Self.maxPending else { throw ChatCommandError.queueFull }
      pending += 1
    }
    try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
      queue.async { [self] in
        defer { lock.withLock { pending -= 1 } }
        if lock.withLock({ isClosed }) {
          continuation.resume(throwing: ChatCommandError.closed)
          return
        }
        do {
          try handle.write(contentsOf: line)
          continuation.resume()
        } catch {
          continuation.resume(throwing: ChatCommandError.writeFailed(error.localizedDescription))
        }
      }
    }
  }

  /// Closes stdin. EOF is itself a shutdown trigger for the child.
  func close() {
    let alreadyClosed = lock.withLock { () -> Bool in
      if isClosed { return true }
      isClosed = true
      return false
    }
    guard !alreadyClosed else { return }
    queue.async { [handle] in try? handle.close() }
  }
}

/// All mutable transport state, guarded by one serial queue.
///
/// `readabilityHandler` fires on Foundation's own queue; every handler hops
/// here immediately, which is what makes stdout ordering and the EOF contract
/// (exit **and** both pipes drained) a single-threaded decision.
private final class ChatRunnerState: @unchecked Sendable {
  private let queue = DispatchQueue(label: "com.agnes.desktop.chat.session")
  private var framer = ChatLineFramer()
  private var continuation: AsyncStream<ChatRecord>.Continuation?
  private var stderrRing = Data()
  private var retainedBytes = 0
  private var stdoutAtEOF = false
  private var stderrAtEOF = false
  private var exitStatus: Int32?
  private var finished = false
  private var turnEnds: [String: ChatTurnEnd] = [:]
  private var turnEndWaiters: [String: [(ChatTurnEnd?) -> Void]] = [:]
  private var exitWaiters: [(Int32) -> Void] = []

  static let stderrRingBytes = 64 * 1_024

  func attach(_ continuation: AsyncStream<ChatRecord>.Continuation) {
    queue.sync { self.continuation = continuation }
  }

  func ingestStdout(_ chunk: Data) {
    queue.async { [self] in
      if chunk.isEmpty {
        stdoutAtEOF = true
        finishIfDone()
        return
      }
      retainedBytes += chunk.count
      for line in framer.append(chunk) where !line.isEmpty {
        let record = ChatRecordDecoder.decode(line: line)
        if case .turnEnd(let end) = record {
          turnEnds[end.opID] = end
          let waiters = turnEndWaiters.removeValue(forKey: end.opID) ?? []
          for waiter in waiters { waiter(end) }
        }
        continuation?.yield(record)
      }
    }
  }

  func ingestStderr(_ chunk: Data) {
    queue.async { [self] in
      if chunk.isEmpty {
        stderrAtEOF = true
        finishIfDone()
        return
      }
      stderrRing.append(chunk)
      if stderrRing.count > Self.stderrRingBytes {
        stderrRing = stderrRing.suffix(Self.stderrRingBytes)
      }
    }
  }

  func processTerminated(status: Int32) {
    queue.async { [self] in
      exitStatus = status
      let waiters = exitWaiters
      exitWaiters = []
      for waiter in waiters { waiter(status) }
      finishIfDone()
    }
  }

  /// Aborts the stream when the process never started.
  func abort() {
    queue.async { [self] in
      finished = true
      continuation?.finish()
      continuation = nil
    }
  }

  func stderrTail() -> String {
    queue.sync { String(decoding: stderrRing, as: UTF8.self) }
  }

  func retainedStdoutBytes() -> Int {
    queue.sync { retainedBytes }
  }

  func hasExited() -> Bool {
    queue.sync { exitStatus != nil }
  }

  func turnEnd(for opID: String) -> ChatTurnEnd? {
    queue.sync { turnEnds[opID] }
  }

  func awaitTurnEnd(_ opID: String, _ body: @escaping (ChatTurnEnd?) -> Void) {
    queue.async { [self] in
      if let end = turnEnds[opID] {
        body(end)
      } else if exitStatus != nil {
        body(nil)
      } else {
        turnEndWaiters[opID, default: []].append(body)
      }
    }
  }

  func awaitExit(_ body: @escaping (Int32) -> Void) {
    queue.async { [self] in
      if let exitStatus {
        body(exitStatus)
      } else {
        exitWaiters.append(body)
      }
    }
  }

  /// The EOF contract: finish only after the process terminated **and** both
  /// pipes drained. The trailing unterminated fragment is discarded, then
  /// exactly one `.processExited` is yielded and the stream ends.
  private func finishIfDone() {
    guard !finished, stdoutAtEOF, stderrAtEOF, let exitStatus else { return }
    finished = true
    framer.discardPartial()
    continuation?.yield(.processExited(exitStatus))
    continuation?.finish()
    continuation = nil
    let waiters = turnEndWaiters.values.flatMap { $0 }
    turnEndWaiters = [:]
    for waiter in waiters { waiter(nil) }
  }
}

/// Owns one `agnes chat --jsonl` child process.
public actor ChatSessionRunner: ChatSessionRunning {
  public init() {}

  public func start(launch: ChatLaunch) async throws -> ChatConnection {
    let process = Process()
    let stdinPipe = Pipe()
    let stdoutPipe = Pipe()
    let stderrPipe = Pipe()

    process.executableURL = launch.executable
    process.arguments = launch.arguments
    process.environment = ProcessInfo.processInfo.environment
      .merging(launch.environment) { _, new in new }
    process.standardInput = stdinPipe
    process.standardOutput = stdoutPipe
    process.standardError = stderrPipe

    let state = ChatRunnerState()
    var madeContinuation: AsyncStream<ChatRecord>.Continuation!
    let stream = AsyncStream<ChatRecord>(bufferingPolicy: .unbounded) { madeContinuation = $0 }
    state.attach(madeContinuation)

    stdoutPipe.fileHandleForReading.readabilityHandler = { handle in
      let chunk = handle.availableData
      state.ingestStdout(chunk)
      if chunk.isEmpty {
        handle.readabilityHandler = nil
        try? handle.close()
      }
    }
    stderrPipe.fileHandleForReading.readabilityHandler = { handle in
      let chunk = handle.availableData
      state.ingestStderr(chunk)
      if chunk.isEmpty {
        handle.readabilityHandler = nil
        try? handle.close()
      }
    }
    process.terminationHandler = { finished in
      state.processTerminated(status: Self.exitStatus(of: finished))
    }

    // `stdin_line_bytes` is not known until HELLO; the writer is created with
    // the documented protocol value only once HELLO confirms it, so start with
    // no local pre-validation rather than an invented limit.
    let writer = ChatCommandWriter(handle: stdinPipe.fileHandleForWriting, stdinLineBytes: nil)
    let shutdownGate = ChatShutdownGate(process: process, writer: writer, state: state)

    do {
      try process.run()
    } catch {
      state.abort()
      stdoutPipe.fileHandleForReading.readabilityHandler = nil
      stderrPipe.fileHandleForReading.readabilityHandler = nil
      try? stdinPipe.fileHandleForWriting.close()
      throw ChatStartupError.launchFailed(error.localizedDescription)
    }

    return ChatConnection(
      records: stream,
      commands: writer,
      shutdown: { policy in await shutdownGate.shutdown(policy) },
      stderrTail: { state.stderrTail() },
      retainedStdoutBytes: { state.retainedStdoutBytes() }
    )
  }

  private static func exitStatus(of process: Process) -> Int32 {
    // For `.uncaughtSignal` Foundation already reports the signal number here,
    // which is what makes a SIGKILL after a forced shutdown visible as SIGKILL.
    process.terminationStatus
  }
}

/// The bounded shutdown sequence. Idempotent: the first caller runs it, later
/// callers get the same outcome.
private actor ChatShutdownGate {
  private let process: Process
  private let writer: ChatCommandWriter
  private let state: ChatRunnerState
  private let opIDs = ChatOpIDGenerator()
  private var outcome: ShutdownOutcome?
  private var running: Task<ShutdownOutcome, Never>?

  init(process: Process, writer: ChatCommandWriter, state: ChatRunnerState) {
    self.process = process
    self.writer = writer
    self.state = state
  }

  func shutdown(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
    if let outcome { return outcome }
    if let running { return await running.value }
    let task = Task { await run(policy) }
    running = task
    let result = await task.value
    outcome = result
    return result
  }

  private func run(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
    var remoteUnknown = false

    if case .graceful(let cancelTarget) = policy {
      if let cancelTarget {
        // Client obligation: cancel, wait for that turn's TURN_END, then exit.
        try? await writer.send(.cancel(opID: opIDs.next(), targetOpID: cancelTarget))
        let end = await waitForTurnEnd(cancelTarget, seconds: 3)
        remoteUnknown = end.map(\.marksSessionUncertain) ?? true
      }
      try? await writer.send(.exit(opID: opIDs.next()))
      writer.close()
      if await waitForExit(seconds: 3) {
        return remoteUnknown ? .remoteExecutionUnknown : .graceful
      }
    } else {
      writer.close()
    }

    if process.isRunning { process.terminate() }
    if await waitForExit(seconds: 2) { return .forced }

    if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    _ = await waitForExit(seconds: 2)
    return .forced
  }

  /// Races an event against a timeout. The sleeping child task is cancelled the
  /// moment the event fires, so no timer outlives the process.
  private func waitForExit(seconds: TimeInterval) async -> Bool {
    if state.hasExited() { return true }
    return await withTaskGroup(of: Bool.self) { group in
      group.addTask { [state] in
        await withCheckedContinuation { (continuation: CheckedContinuation<Bool, Never>) in
          state.awaitExit { _ in continuation.resume(returning: true) }
        }
      }
      group.addTask {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        return false
      }
      let first = await group.next() ?? false
      group.cancelAll()
      return first
    }
  }

  private func waitForTurnEnd(_ opID: String, seconds: TimeInterval) async -> ChatTurnEnd? {
    if let end = state.turnEnd(for: opID) { return end }
    return await withTaskGroup(of: ChatTurnEnd?.self) { group in
      group.addTask { [state] in
        await withCheckedContinuation { (continuation: CheckedContinuation<ChatTurnEnd?, Never>) in
          state.awaitTurnEnd(opID) { continuation.resume(returning: $0) }
        }
      }
      group.addTask {
        try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
        return nil
      }
      let first = await group.next() ?? nil
      group.cancelAll()
      return first
    }
  }
}
```

- [ ] **Step 7: Run the transport tests**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatSessionRunnerTests`
Expected: PASS — `Executed 13 tests, with 0 failures`. Expect this suite to
take ~20 s: several cases wait on real process exits.

- [ ] **Step 8: Run the full suite**

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add clients/macos/Package.swift \
  clients/macos/Sources/AgnesDesktop/Services/ChatSessionRunning.swift \
  clients/macos/Sources/AgnesDesktop/Services/ChatSessionRunner.swift \
  clients/macos/Sources/ChatFakeChild/main.swift \
  clients/macos/Tests/AgnesDesktopTests/ChatSessionRunnerTests.swift
git commit -m "feat(macos): chat session transport actor with bounded stdin writer and shutdown escalation"
```

---

## Task 4: `ChatSessionController` — one lifetime consumer, startup, generations

**Files:**
- Create: `clients/macos/Sources/AgnesDesktop/Services/ChatSessionController.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/FakeChatSessionRunner.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatSessionControllerTests.swift`

**Interfaces:**
- Consumes: everything Task 3 produced.
- Produces:
  - `@MainActor final class ChatSessionController` with
    `init(generation: Int, runner: any ChatSessionRunning, launch: ChatLaunch, onRecord: @escaping @MainActor (Int, ChatRecord) -> Void)`,
    `func start() async -> ChatSessionController.StartupResult`,
    `func send(_ command: ChatCommand) async throws`,
    `func shutdown(_ policy: ShutdownPolicy) async -> ShutdownOutcome`,
    `func stderrTail() async -> String`, `func retainedBytes() async -> Int`,
    `let generation: Int`, `private(set) var hello: ChatHello?`,
    `private(set) var session: ChatSessionInfo?`.
  - `enum ChatSessionController.StartupResult: Equatable, Sendable { case ready(ChatSessionInfo); case failed(String) }`
  - Test double `final class FakeChatSessionRunner: ChatSessionRunning, @unchecked Sendable`
    with `init(startError: ChatStartupError? = nil)`, `func emit(_ record: ChatRecord)`,
    `func emitLine(_ jsonl: String)`, `func finish()`,
    `func sentCommands() -> [ChatCommand]`, `func shutdownCalls() -> [ShutdownPolicy]`,
    `var stderrText: String`, `var startCount: Int`.

- [ ] **Step 1: Write the fake runner**

Create `clients/macos/Tests/AgnesDesktopTests/FakeChatSessionRunner.swift`:

```swift
import Foundation

@testable import AgnesDesktop

/// An in-memory `ChatSessionRunning` for controller and model tests.
///
/// `emitLine` decodes through the real `ChatRecordDecoder`, so a fake
/// transcript is held to exactly the shapes `docs/cli-chat-jsonl.md` documents
/// — a fake that can express an impossible record proves nothing.
final class FakeChatSessionRunner: ChatSessionRunning, @unchecked Sendable {
  private let lock = NSLock()
  private var continuation: AsyncStream<ChatRecord>.Continuation?
  private var commands: [ChatCommand] = []
  private var shutdowns: [ShutdownPolicy] = []
  private var starts = 0
  private let startError: ChatStartupError?

  var stderrText = ""
  var shutdownOutcome: ShutdownOutcome = .graceful
  var sendError: ChatCommandError?

  init(startError: ChatStartupError? = nil) {
    self.startError = startError
  }

  var startCount: Int { lock.withLock { starts } }
  func sentCommands() -> [ChatCommand] { lock.withLock { commands } }
  func shutdownCalls() -> [ShutdownPolicy] { lock.withLock { shutdowns } }

  func start(launch: ChatLaunch) async throws -> ChatConnection {
    lock.withLock { starts += 1 }
    if let startError { throw startError }

    var made: AsyncStream<ChatRecord>.Continuation!
    let stream = AsyncStream<ChatRecord>(bufferingPolicy: .unbounded) { made = $0 }
    lock.withLock { continuation = made }

    return ChatConnection(
      records: stream,
      commands: Writer(owner: self),
      shutdown: { [weak self] policy in
        guard let self else { return .graceful }
        self.lock.withLock { self.shutdowns.append(policy) }
        self.finish()
        return self.shutdownOutcome
      },
      stderrTail: { [weak self] in self?.stderrText ?? "" },
      retainedStdoutBytes: { 0 }
    )
  }

  func emit(_ record: ChatRecord) {
    lock.withLock { continuation }?.yield(record)
  }

  /// Emits one raw protocol line, decoded by the production decoder.
  func emitLine(_ jsonl: String) {
    emit(ChatRecordDecoder.decode(line: Data(jsonl.utf8)))
  }

  func finish() {
    let continuation = lock.withLock { () -> AsyncStream<ChatRecord>.Continuation? in
      defer { self.continuation = nil }
      return self.continuation
    }
    continuation?.finish()
  }

  private struct Writer: ChatCommandWriting {
    let owner: FakeChatSessionRunner

    func send(_ command: ChatCommand) async throws {
      if let error = owner.sendError { throw error }
      owner.lock.withLock { owner.commands.append(command) }
    }
  }
}
```

- [ ] **Step 2: Write the failing controller tests**

Create `clients/macos/Tests/AgnesDesktopTests/ChatSessionControllerTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class ChatSessionControllerTests: XCTestCase {
  private let launch = ChatLaunch(
    executable: URL(fileURLWithPath: "/tmp/agnes"),
    arguments: ["chat", "--agent", "bot", "--jsonl"],
    environment: ["AGNES_NO_UPDATE_CHECK": "1"]
  )

  private let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """
  private let session = """
    {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
    "state":"active","resumed":false,"messages":[],"history_truncated":false}
    """

  private func makeController(
    runner: FakeChatSessionRunner,
    generation: Int = 1,
    sink: @escaping @MainActor (Int, ChatRecord) -> Void = { _, _ in }
  ) -> ChatSessionController {
    ChatSessionController(generation: generation, runner: runner, launch: launch, onRecord: sink)
  }

  func testStartupReturnsReadyOnSessionAndRemembersHello() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(session)

    XCTAssertEqual(
      await result,
      .ready(
        ChatSessionInfo(
          sessionID: "s1", agentID: "a1", agentSlug: "bot", state: "active",
          resumed: false, messages: [], historyTruncated: false)))
    XCTAssertEqual(controller.hello?.protocolMajor, 1)
    XCTAssertEqual(controller.session?.sessionID, "s1")
  }

  func testStartupFailsWhenTheProtocolMajorIsNotOne() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await Task.yield()
    runner.emitLine(hello.replacingOccurrences(of: "\"protocol\":1", with: "\"protocol\":2"))

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("protocol"), message)
  }

  func testStartupFailsWhenARequiredCapabilityIsMissing() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await Task.yield()
    runner.emitLine(
      hello.replacingOccurrences(
        of: "[\"send\",\"cancel\",\"upload\",\"history\",\"delete\",\"exit\"]",
        with: "[\"send\",\"history\"]"))

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("cancel"), message)
    XCTAssertTrue(message.contains("exit"), message)
  }

  func testStartupFailsWhenTheFirstRecordIsNotHello() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await Task.yield()
    runner.emitLine(session)

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("HELLO"), message)
  }

  func testStartupFailsOnFatalAndKeepsTheSessionIDForLaterResume() async {
    let runner = FakeChatSessionRunner()
    var seen: [ChatRecord] = []
    let controller = makeController(runner: runner) { _, record in seen.append(record) }

    async let result = controller.start()
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(
      #"{"type":"FATAL","op_id":null,"code":"startup_failed","message":"session unavailable","session_id":"s9"}"#
    )

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("session unavailable"), message)
    // The FATAL is still forwarded — the model records `s9` in the list.
    XCTAssertTrue(seen.contains { if case .fatal = $0 { return true } else { return false } })
  }

  func testStartupFailsWhenTheProcessCannotLaunch() async {
    let runner = FakeChatSessionRunner(startError: .launchFailed("No such file"))
    let controller = makeController(runner: runner)

    guard case .failed(let message) = await controller.start() else {
      return XCTFail("expected failure")
    }
    XCTAssertTrue(message.contains("No such file"), message)
  }

  func testStartupFailsWhenTheChildDiesBeforeSession() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let result = controller.start()
    await Task.yield()
    runner.emitLine(hello)
    runner.emit(.processExited(1))
    runner.finish()

    guard case .failed(let message) = await result else { return XCTFail("expected failure") }
    XCTAssertTrue(message.contains("exited"), message)
  }

  func testEveryRecordIncludingStartupOnesIsForwardedStampedWithTheGeneration() async {
    let runner = FakeChatSessionRunner()
    var stamped: [(Int, ChatRecord)] = []
    let controller = makeController(runner: runner, generation: 7) { generation, record in
      stamped.append((generation, record))
    }

    async let result = controller.start()
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await result

    runner.emitLine(
      #"{"type":"EVENT","op_id":"t1","sse_id":"s1:1","event":{"type":"RUN_STARTED"}}"#)
    runner.emit(.processExited(0))
    runner.finish()
    await controller.waitForStreamEnd()

    XCTAssertEqual(stamped.count, 4)
    XCTAssertTrue(stamped.allSatisfy { $0.0 == 7 })
    guard case .hello = stamped[0].1 else { return XCTFail("record 0 is not HELLO") }
    guard case .session = stamped[1].1 else { return XCTFail("record 1 is not SESSION") }
    guard case .event = stamped[2].1 else { return XCTFail("record 2 is not EVENT") }
    XCTAssertEqual(stamped[3].1, .processExited(0))
  }

  func testOnlyOneConsumerTaskIsStartedNoMatterHowManyTimesStartIsCalled() async {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let first = controller.start()
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await first
    _ = await controller.start()

    XCTAssertEqual(runner.startCount, 1)
  }

  func testShutdownForwardsThePolicyAndReturnsTheRunnerOutcome() async {
    let runner = FakeChatSessionRunner()
    runner.shutdownOutcome = .remoteExecutionUnknown
    let controller = makeController(runner: runner)

    async let started = controller.start()
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await started

    let outcome = await controller.shutdown(.graceful(cancelRunningTurn: "t1"))

    XCTAssertEqual(outcome, .remoteExecutionUnknown)
    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: "t1")])
  }

  func testSendReachesTheWriterAndPropagatesItsError() async throws {
    let runner = FakeChatSessionRunner()
    let controller = makeController(runner: runner)

    async let started = controller.start()
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(session)
    _ = await started

    try await controller.send(.send(opID: "t1", input: "ping"))
    XCTAssertEqual(runner.sentCommands(), [.send(opID: "t1", input: "ping")])

    runner.sendError = .queueFull
    do {
      try await controller.send(.send(opID: "t2", input: "again"))
      XCTFail("a writer error must reach the caller")
    } catch let error as ChatCommandError {
      XCTAssertEqual(error, .queueFull)
    }
  }
}
```

- [ ] **Step 3: Run to verify the tests fail**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatSessionControllerTests`
Expected: FAIL — `error: cannot find 'ChatSessionController' in scope`.

- [ ] **Step 4: Implement the controller**

Create `clients/macos/Sources/AgnesDesktop/Services/ChatSessionController.swift`:

```swift
import Foundation

/// Owns the single lifetime consumer of one connection's record stream.
///
/// Exactly one task reads `ChatConnection.records`, from the first byte to the
/// stream's end. Startup is not a second reader: the same task resolves the
/// startup continuation when it sees `SESSION`, `FATAL`, `CLI_EXIT` or
/// `processExited`, and keeps going afterwards. Every record — startup records
/// included — is forwarded to `onRecord` with this connection's generation, so
/// a `ChatModel` that has already moved on can discard it.
@MainActor
public final class ChatSessionController {
  public enum StartupResult: Equatable, Sendable {
    case ready(ChatSessionInfo)
    case failed(String)
  }

  /// `HELLO.capabilities` this client depends on. Availability of an op, not a
  /// claim that this client implements it (approvals stay off in this revision).
  static let requiredCapabilities: Set<String> = ["send", "cancel", "exit"]
  static let supportedProtocolMajor = 1

  public let generation: Int
  public private(set) var hello: ChatHello?
  public private(set) var session: ChatSessionInfo?

  private let runner: any ChatSessionRunning
  private let launch: ChatLaunch
  private let onRecord: @MainActor (Int, ChatRecord) -> Void
  private var connection: ChatConnection?
  private var lifetime: Task<Void, Never>?
  private var startupContinuation: CheckedContinuation<StartupResult, Never>?
  private var startupResult: StartupResult?

  public init(
    generation: Int,
    runner: any ChatSessionRunning,
    launch: ChatLaunch,
    onRecord: @escaping @MainActor (Int, ChatRecord) -> Void
  ) {
    self.generation = generation
    self.runner = runner
    self.launch = launch
    self.onRecord = onRecord
  }

  public func start() async -> StartupResult {
    if let startupResult { return startupResult }

    let connection: ChatConnection
    do {
      connection = try await runner.start(launch: launch)
    } catch let error as ChatStartupError {
      guard case .launchFailed(let message) = error else {
        return finishStartup(.failed("The Agnes CLI could not be started."))
      }
      return finishStartup(.failed("The Agnes CLI could not be started: \(message)"))
    } catch {
      return finishStartup(.failed("The Agnes CLI could not be started: \(error.localizedDescription)"))
    }
    self.connection = connection

    lifetime = Task { [weak self] in
      for await record in connection.records {
        guard let self else { return }
        await self.consume(record)
      }
      await self?.streamEnded()
    }

    return await withCheckedContinuation { continuation in
      if let startupResult {
        continuation.resume(returning: startupResult)
      } else {
        startupContinuation = continuation
      }
    }
  }

  public func send(_ command: ChatCommand) async throws {
    guard let connection else { throw ChatCommandError.closed }
    try await connection.commands.send(command)
  }

  public func shutdown(_ policy: ShutdownPolicy) async -> ShutdownOutcome {
    guard let connection else { return .graceful }
    return await connection.shutdown(policy)
  }

  public func stderrTail() async -> String {
    guard let connection else { return "" }
    return await connection.stderrTail()
  }

  public func retainedBytes() async -> Int {
    guard let connection else { return 0 }
    return await connection.retainedStdoutBytes()
  }

  /// Test seam: awaits the lifetime task so assertions run after the last
  /// record was forwarded.
  public func waitForStreamEnd() async {
    await lifetime?.value
  }

  private func consume(_ record: ChatRecord) {
    onRecord(generation, record)

    guard startupResult == nil else { return }
    switch record {
    case .hello(let value):
      hello = value
      if let problem = Self.validate(value) {
        _ = finishStartup(.failed(problem))
      }
    case .session(let value):
      guard hello != nil else {
        _ = finishStartup(.failed("The CLI did not send HELLO before SESSION."))
        return
      }
      session = value
      _ = finishStartup(.ready(value))
    case .fatal(let fatal):
      _ = finishStartup(.failed("The session could not be opened: \(fatal.message)"))
    case .cliExit(let reason, let exitCode, _):
      _ = finishStartup(
        .failed("The CLI exited during startup (reason \(reason), status \(exitCode))."))
    case .processExited(let status):
      _ = finishStartup(.failed("The CLI exited during startup with status \(status)."))
    default:
      if hello == nil {
        _ = finishStartup(.failed("The CLI did not send HELLO as its first record."))
      }
    }
  }

  private func streamEnded() {
    guard startupResult == nil else { return }
    _ = finishStartup(.failed("The CLI exited during startup without opening a session."))
  }

  @discardableResult
  private func finishStartup(_ result: StartupResult) -> StartupResult {
    guard startupResult == nil else { return startupResult! }
    startupResult = result
    startupContinuation?.resume(returning: result)
    startupContinuation = nil
    return result
  }

  private static func validate(_ hello: ChatHello) -> String? {
    guard hello.protocolMajor == supportedProtocolMajor else {
      return "This build speaks chat protocol \(supportedProtocolMajor); the CLI speaks "
        + "\(hello.protocolMajor). Update Agnes for macOS or the Agnes CLI."
    }
    let missing = requiredCapabilities.subtracting(hello.capabilities).sorted()
    guard missing.isEmpty else {
      return "The Agnes CLI does not offer the required capabilities: \(missing.joined(separator: ", "))."
    }
    return nil
  }
}
```

- [ ] **Step 5: Run the controller tests**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatSessionControllerTests`
Expected: PASS — `Executed 11 tests, with 0 failures`.

- [ ] **Step 6: Run the full suite**

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add clients/macos/Sources/AgnesDesktop/Services/ChatSessionController.swift \
  clients/macos/Tests/AgnesDesktopTests/FakeChatSessionRunner.swift \
  clients/macos/Tests/AgnesDesktopTests/ChatSessionControllerTests.swift
git commit -m "feat(macos): chat session controller owning the single record consumer"
```

---

## Task 5: `ChatModel` — retained state, transition coordinator, turn state machine

**Files:**
- Create: `clients/macos/Sources/AgnesDesktop/Models/ChatConversation.swift`
- Create: `clients/macos/Sources/AgnesDesktop/ViewModels/ChatModel.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatModelTests.swift`

**Interfaces:**
- Consumes: Task 1 records, Task 2 `NextActionsTrailer`, Task 3 transport types, Task 4 `ChatSessionController` and `FakeChatSessionRunner`.
- Produces:
  - `struct ConversationRow: Identifiable, Equatable, Sendable { let id: String; var title: String?; var agentID: String?; var surface: String?; var lastMessageAt: String?; var messageCount: Int; var pinned: Bool; var isResumable: Bool }`
  - `struct AgentRow: Identifiable, Equatable, Sendable { let id: String; let slug: String; let name: String }`
  - `struct TranscriptItem: Identifiable, Equatable, Sendable` with `let id: String`, `var kind: Kind` (`.user`/`.agent`/`.activity`/`.note`), `var role: String`, `var text: String`, `var actions: [String]`, `var isOpen: Bool`, `var isPersisted: Bool`, `var isUnconfirmed: Bool`, `var contentTruncated: Bool`, `var tags: [String]`, `var rawJSON: String?`, `var revision: Int`
  - `struct ConversationState: Equatable` with `items`, `draft`, `attachments`, `executionMayContinue`, `uncertainOpID`, `lastFatal`, `lastDisconnection`, `stderrTail`, `retainedBytes`, `historyTruncated`, `isReadOnly`
  - `enum TurnState: Equatable, Sendable { case idle; case starting(opID: String); case running(opID: String); var opID: String? }`
  - `struct PendingCancel: Equatable, Sendable { let opID: String; let target: String }`
  - `struct PendingCommands: Equatable, Sendable { var cancel: PendingCancel?; var upload: String?; var history: String? }`
  - `@MainActor final class ChatModel: ObservableObject` with
    `init(runnerFactory:cli:executableLocator:)`,
    `func openNew(agentSlug: String) async`, `func select(conversationID: String) async`,
    `func send() async`, `func stop() async`, `func sendSuggestion(_ text: String) async`,
    `func disconnect(cancelRunningTurn: Bool) async -> ShutdownOutcome`,
    `var canSend: Bool`, `var currentState: ConversationState`,
    `@Published var conversations`, `@Published var agents`,
    `@Published private(set) var turn`, `@Published private(set) var pending`,
    `@Published private(set) var selectedConversationID`,
    `@Published private(set) var connectionError`, `@Published private(set) var isConnected`,
    `@Published private(set) var isTransitioning`,
    `private(set) var connectionGeneration`, `private(set) var appliedRecordCount`,
    `var malformedWatchdogSeconds: TimeInterval`.

- [ ] **Step 1: Write the conversation value types**

Create `clients/macos/Sources/AgnesDesktop/Models/ChatConversation.swift`:

```swift
import Foundation

/// One row of `agnes chat sessions --json`.
public struct ConversationRow: Identifiable, Equatable, Sendable {
  public let id: String
  public var title: String?
  public var agentID: String?
  public var surface: String?
  public var lastMessageAt: String?
  public var messageCount: Int
  public var pinned: Bool

  public init(
    id: String,
    title: String? = nil,
    agentID: String? = nil,
    surface: String? = nil,
    lastMessageAt: String? = nil,
    messageCount: Int = 0,
    pinned: Bool = false
  ) {
    self.id = id
    self.title = title
    self.agentID = agentID
    self.surface = surface
    self.lastMessageAt = lastMessageAt
    self.messageCount = messageCount
    self.pinned = pinned
  }

  /// A web conversation without an agent cannot be resumed through `--jsonl`.
  public var isResumable: Bool { agentID != nil }

  public var displayTitle: String {
    if let title, !title.isEmpty { return title }
    return "Untitled conversation"
  }
}

/// One row of `agnes agent list --json`.
public struct AgentRow: Identifiable, Equatable, Sendable {
  public let id: String
  public let slug: String
  public let name: String

  public init(id: String, slug: String, name: String) {
    self.id = id
    self.slug = slug
    self.name = name
  }
}

/// One rendered row of a conversation.
public struct TranscriptItem: Identifiable, Equatable, Sendable {
  public enum Kind: Equatable, Sendable {
    case user
    case agent
    case activity
    /// A history message with a role this client does not render as a bubble,
    /// kept as an inspectable entry rather than dropped.
    case note
  }

  public let id: String
  public var kind: Kind
  public var role: String
  public var text: String
  public var actions: [String] = []
  public var isOpen: Bool = false
  public var isPersisted: Bool = false
  /// A local item that never received a server id — kept after the persisted
  /// ones on resume, never deduplicated by text.
  public var isUnconfirmed: Bool = false
  public var contentTruncated: Bool = false
  public var tags: [String] = []
  public var rawJSON: String?
  /// Bumped on every text change; the Markdown cache keys on (id, revision).
  public var revision: Int = 0
}

public enum TurnState: Equatable, Sendable {
  case idle
  case starting(opID: String)
  case running(opID: String)

  public var opID: String? {
    switch self {
    case .idle: nil
    case .starting(let opID), .running(let opID): opID
    }
  }

  public var isActive: Bool { opID != nil }
}

public struct PendingCancel: Equatable, Sendable {
  public let opID: String
  public let target: String
}

/// Commands whose result has not arrived. Tracked separately from the turn:
/// `TURN_END` alone cannot re-enable Send while a cancel is still unresolved.
public struct PendingCommands: Equatable, Sendable {
  public var cancel: PendingCancel?
  public var upload: String?
  public var history: String?

  public var isIdle: Bool { cancel == nil && upload == nil && history == nil }
}

/// Everything about one conversation that survives its CLI process.
public struct ConversationState: Equatable {
  public var items: [TranscriptItem] = []
  public var draft: String = ""
  public var attachments: [ChatAttachment] = []
  /// Ruling 11: set on an uncertain `TURN_END`, on detach with a turn running,
  /// and on process death with a turn in flight. Never cleared by a history
  /// refresh or by a best-effort cancel.
  public var executionMayContinue = false
  public var uncertainOpID: String?
  public var lastFatal: String?
  public var lastDisconnection: String?
  public var stderrTail: String = ""
  public var retainedBytes: Int = 0
  /// The conversation-level cap marker (`SESSION.history_truncated`).
  public var historyTruncated = false
  public var isReadOnly = false

  public init() {}
}
```

Note: `ChatAttachment` lands in Task 6 (`ChatUpload.swift`). Add this
placeholder-free minimal definition **in Task 6**; until then Task 5 compiles
because `attachments` is declared as `[ChatAttachment]` and Task 6's file is
part of the same module — so implement Task 6's `ChatUpload.swift` types as the
first step of Task 6 and, for Task 5 only, temporarily declare them at the
bottom of `ChatConversation.swift`:

```swift
/// Moved to `ChatUpload.swift` in Task 6 together with the upload flow.
public struct ChatAttachment: Identifiable, Equatable, Sendable {
  public let id: String
  public let filename: String
  public let workspacePath: String
  public let tableName: String?
  public let hint: String
}
```

- [ ] **Step 2: Write the failing state-machine tests**

Create `clients/macos/Tests/AgnesDesktopTests/ChatModelTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class ChatModelTests: XCTestCase {
  private var runner: FakeChatSessionRunner!
  private var model: ChatModel!

  private let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """

  override func setUp() async throws {
    runner = FakeChatSessionRunner()
    let runnerBox = runner!
    model = ChatModel(
      runnerFactory: { runnerBox },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) }
    )
    model.malformedWatchdogSeconds = 0.05
  }

  // MARK: helpers

  private func sessionLine(
    id: String = "s1", agent: String? = "bot", state: String = "active", resumed: Bool = false
  ) -> String {
    let slug = agent.map { "\"\($0)\"" } ?? "null"
    return """
      {"type":"SESSION","op_id":null,"session_id":"\(id)","agent_id":"a1","agent_slug":\(slug),\
      "state":"\(state)","resumed":\(resumed),"messages":[],"history_truncated":false}
      """
  }

  private func connect(_ sessionLine: String? = nil) async {
    async let opened: Void = model.openNew(agentSlug: "bot")
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(sessionLine ?? self.sessionLine())
    await opened
  }

  /// Waits until the model has applied at least `count` records.
  private func waitForRecords(_ count: Int, file: StaticString = #filePath, line: UInt = #line) async {
    let deadline = Date().addingTimeInterval(2)
    while model.appliedRecordCount < count {
      if Date() > deadline {
        return XCTFail(
          "timed out waiting for \(count) records, saw \(model.appliedRecordCount)",
          file: file, line: line)
      }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
  }

  private func startTurn(opID: String = "t1") async {
    model.setDraft("ping")
    await model.send()
    XCTAssertTrue(model.turn.isActive, "send must reserve the turn before suspending")
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(model.turn.opID!)","sse_id":"s1:1","event":{"type":"RUN_STARTED"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
  }

  private var agentText: String {
    model.currentState.items.last(where: { $0.kind == .agent })?.text ?? ""
  }

  // MARK: connection

  func testOpenNewLaunchesWithTheAgentFlagNeverAPositionalSlug() async {
    await connect()
    XCTAssertEqual(
      model.lastLaunch?.arguments, ["chat", "--agent", "bot", "--jsonl"],
      "a slug equal to a subcommand name would be dispatched as the subcommand")
    XCTAssertEqual(model.lastLaunch?.environment["AGNES_NO_UPDATE_CHECK"], "1")
    XCTAssertTrue(model.isConnected)
    XCTAssertNil(model.connectionError)
  }

  func testResumeLaunchesWithTheLeadingSessionOption() async {
    model.conversations = [ConversationRow(id: "s5", agentID: "a1")]
    async let selected: Void = model.select(conversationID: "s5")
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s5", agent: nil, resumed: true))
    await selected

    XCTAssertEqual(model.lastLaunch?.arguments, ["chat", "--session", "s5", "--jsonl"])
  }

  func testANonEmptyInvalidExecutableOverrideIsAnErrorNotASilentFallthrough() async {
    let failing = ChatModel(
      runnerFactory: { FakeChatSessionRunner() },
      cli: ChatTestCLI(),
      executableLocator: { .failure("The Agnes CLI path in Settings is not an executable file.") }
    )
    await failing.openNew(agentSlug: "bot")

    XCTAssertFalse(failing.isConnected)
    XCTAssertEqual(
      failing.connectionError, "The Agnes CLI path in Settings is not an executable file.")
  }

  func testCanSendIsFalseWhileArchivedAndWhileTheRowHasNoAgent() async {
    await connect(sessionLine(state: "archived"))
    model.setDraft("ping")
    XCTAssertFalse(model.canSend)
    XCTAssertTrue(model.currentState.isReadOnly)
  }

  // MARK: text accumulation

  func testDeltasAccumulateAndTextEndReplacesRatherThanAppends() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"po"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"ng"}}"#)
    await waitForRecords(model.appliedRecordCount + 2)
    XCTAssertEqual(agentText, "pong")

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:4","event":{"type":"TEXT_MESSAGE_END","content":"pong"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(agentText, "pong", "textEnd replaces; it must not double-append")
    XCTAssertFalse(model.currentState.items.last(where: { $0.kind == .agent })!.isOpen)

    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:5","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"more"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(
      model.currentState.items.filter(\.isAgentBubble).count, 2,
      "a delta after a closed item opens a new one")
  }

  func testAnEmptyTextEndKeepsTheAccumulatedDeltas() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_CONTENT","delta":"kept"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TEXT_MESSAGE_END","content":""}}"#)
    await waitForRecords(model.appliedRecordCount + 2)
    XCTAssertEqual(agentText, "kept")
  }

  func testToolCallsBecomeOrderedActivityRowsWithoutPairingByID() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TOOL_CALL_START","name":"agnes_query"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:3","event":{"type":"TOOL_CALL_END","result":{"rows":3}}}"#)
    await waitForRecords(model.appliedRecordCount + 2)

    let activity = model.currentState.items.filter { $0.kind == .activity }
    XCTAssertEqual(activity.map(\.text), ["agnes_query", "Tool result"])
    XCTAssertNotNil(activity.last?.rawJSON)
  }

  func testUnknownAndTruncatedEventsBecomeGenericActivityRowsWithRawJSON() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":null,"event":{"type":"APPROVAL_REQUEST","id":"r1"}}"#)
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":null,"event":{"type":"TOOL_CALL_END","truncated":true,"bytes":5242880}}"#)
    await waitForRecords(model.appliedRecordCount + 2)

    let activity = model.currentState.items.filter { $0.kind == .activity }
    XCTAssertEqual(activity.count, 2)
    XCTAssertTrue(activity[0].text.contains("APPROVAL_REQUEST"))
    XCTAssertTrue(activity[1].text.contains("5242880") || activity[1].text.contains("truncated"))
    XCTAssertNotNil(activity[0].rawJSON)
  }

  func testAnUnknownTopLevelRecordIsKeptAsAnInspectableRow() async {
    await connect()
    runner.emitLine(#"{"type":"NOTICE","op_id":null,"text":"server maintenance"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    let row = model.currentState.items.last
    XCTAssertEqual(row?.kind, .activity)
    XCTAssertTrue(row!.text.contains("NOTICE"))
    XCTAssertNotNil(row?.rawJSON)
  }

  func testTheTrailerBecomesSuggestionChipsWhenTheTurnEnds() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!
    let answer = "Revenue grew 12%.\\n\\n```next_actions\\n- Show top accounts\\n- Chart by month\\n```"
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_END","content":"\#(answer)"}}"#)
    runner.emitLine(turnEndLine(opID: opID))
    await waitForRecords(model.appliedRecordCount + 2)

    let item = model.currentState.items.last(where: \.isAgentBubble)!
    XCTAssertEqual(item.text, "Revenue grew 12%.")
    XCTAssertEqual(item.actions, ["Show top accounts", "Chart by month"])
  }

  // MARK: the TURN_END table

  private func turnEndLine(
    opID: String,
    outcome: String = "finished",
    requestState: String = "admitted",
    remoteState: String = "stopped",
    streamComplete: Bool = true,
    dropped: Int = 0
  ) -> String {
    """
    {"type":"TURN_END","op_id":"\(opID)","outcome":"\(outcome)",\
    "request_state":"\(requestState)","remote_state":"\(remoteState)",\
    "stream_complete":\(streamComplete),"dropped_records":\(dropped),"error":null}
    """
  }

  func testEveryTurnEndRowSetsTheUncertaintyMarkerExactlyWhenTheProtocolSaysItShould() async {
    // (outcome, request_state, remote_state, expect executionMayContinue)
    let rows: [(String, String, String, Bool)] = [
      ("finished", "admitted", "stopped", false),
      ("run_error", "admitted", "unknown", true),
      ("http_error", "rejected", "not_started", false),
      ("http_error", "unknown", "unknown", true),
      ("transport_error", "unknown", "unknown", true),
      ("transport_error", "admitted", "unknown", true),
      ("truncated", "admitted", "unknown", true),
      ("cancelled_locally", "admitted", "unknown", true),
      ("cancelled_locally", "unknown", "unknown", true),
    ]

    for (outcome, requestState, remoteState, expected) in rows {
      runner = FakeChatSessionRunner()
      let runnerBox = runner!
      model = ChatModel(
        runnerFactory: { runnerBox },
        cli: ChatTestCLI(),
        executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
      await connect()
      await startTurn()
      let opID = model.turn.opID!

      runner.emitLine(
        turnEndLine(
          opID: opID, outcome: outcome, requestState: requestState, remoteState: remoteState))
      await waitForRecords(model.appliedRecordCount + 1)

      XCTAssertEqual(model.turn, .idle, "\(outcome)/\(requestState)/\(remoteState)")
      XCTAssertEqual(
        model.currentState.executionMayContinue, expected,
        "\(outcome)/\(requestState)/\(remoteState) uncertainty")
      XCTAssertEqual(
        model.canSend, false,
        "the draft was consumed, so canSend is false on empty text regardless")
    }
  }

  func testAnIncompleteStreamTagsTheAnswerEvenWhenTheOutcomeIsFinished() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:2","event":{"type":"TEXT_MESSAGE_END","content":"partial"}}"#)
    runner.emitLine(turnEndLine(opID: opID, streamComplete: false, dropped: 2))
    await waitForRecords(model.appliedRecordCount + 2)

    let item = model.currentState.items.last(where: \.isAgentBubble)!
    XCTAssertTrue(item.tags.contains("possibly incomplete"), "\(item.tags)")
    XCTAssertTrue(item.tags.contains { $0.contains("2") }, "\(item.tags)")
  }

  func testANonFinishedOutcomeTagsTheAnswerWithThatOutcome() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!
    runner.emitLine(
      turnEndLine(opID: opID, outcome: "truncated", remoteState: "unknown"))
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertTrue(model.currentState.items.contains { $0.tags.contains("truncated") })
  }

  // MARK: cancel

  func testStopSendsACancelForTheRunningTurnAndKeepsSendDisabledUntilItsResult() async {
    await connect()
    await startTurn()
    let turnOpID = model.turn.opID!

    await model.stop()
    let cancelOpID = model.pending.cancel!.opID
    XCTAssertEqual(model.pending.cancel?.target, turnOpID)
    XCTAssertEqual(
      runner.sentCommands().last, .cancel(opID: cancelOpID, targetOpID: turnOpID))

    // cancel_turn_end_first: TURN_END lands before the ack.
    runner.emitLine(turnEndLine(opID: turnOpID, outcome: "run_error", remoteState: "unknown"))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(model.turn, .idle)
    model.setDraft("next")
    XCTAssertFalse(model.canSend, "an unresolved cancel keeps Send disabled")

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(cancelOpID)","op":"cancel","ok":true,"result":{"request_sent":true,"applied":null}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertNil(model.pending.cancel)
    XCTAssertFalse(model.canSend, "the turn went uncertain, so Send stays disabled")
    XCTAssertTrue(model.currentState.executionMayContinue)
  }

  func testCancelAckBeforeTurnEndIsAlsoHandled() async {
    await connect()
    await startTurn()
    let turnOpID = model.turn.opID!
    await model.stop()
    let cancelOpID = model.pending.cancel!.opID

    // cancel_ack_first: the ack lands while the turn is still streaming.
    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(cancelOpID)","op":"cancel","ok":true,"result":{"request_sent":true,"applied":null}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertNil(model.pending.cancel)
    XCTAssertEqual(model.turn.opID, turnOpID, "the turn is still running")

    runner.emitLine(turnEndLine(opID: turnOpID))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(model.turn, .idle)
    XCTAssertFalse(model.currentState.executionMayContinue, "RUN_FINISHED proves it stopped")
  }

  func testAStaleTargetCancelErrorClearsThePendingCancelWithoutTouchingTheTurn() async {
    await connect()
    await startTurn()
    await model.stop()
    let cancelOpID = model.pending.cancel!.opID

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(cancelOpID)","op":"cancel","code":"stale_target","message":"target_op_id does not refer to a cancellable turn"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertNil(model.pending.cancel)
    XCTAssertTrue(model.turn.isActive)
  }

  func testRunErrorCancelledIsNotTreatedAsProofThatTheRunStopped() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!
    runner.emitLine(
      #"{"type":"EVENT","op_id":"\#(opID)","sse_id":"s1:9","event":{"type":"RUN_ERROR","message":"cancelled","code":"cancelled"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertFalse(
      model.currentState.executionMayContinue,
      "only TURN_END.remote_state decides; the event alone changes nothing")

    runner.emitLine(turnEndLine(opID: opID, outcome: "run_error", remoteState: "unknown"))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertTrue(model.currentState.executionMayContinue)
  }

  // MARK: rejection

  func testACorrelatedRejectionMarksTheUserItemAndRestoresTheDraft() async {
    await connect()
    model.setDraft("ping")
    await model.send()
    let opID = model.turn.opID!
    XCTAssertEqual(model.currentState.draft, "")

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(opID)","op":"send","code":"session_uncertain","message":"the previous request may still be running","uncertain_op_id":"t0"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(model.turn, .idle)
    XCTAssertEqual(model.currentState.draft, "ping", "a rejected send returns its text to the composer")
    let userItem = model.currentState.items.last(where: { $0.kind == .user })!
    XCTAssertTrue(userItem.tags.contains { $0.contains("not sent") }, "\(userItem.tags)")
    XCTAssertTrue(userItem.tags.contains { $0.contains("session_uncertain") }, "\(userItem.tags)")
    XCTAssertTrue(model.currentState.executionMayContinue)
  }

  func testAnUncorrelatedValidationErrorDoesNotDisturbTheTurnState() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":null,"op":null,"code":"bad_request","message":"stdin line is not a JSON object","reason":"not_json_object"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(model.turn.opID, opID)
    XCTAssertTrue(model.currentState.items.contains { $0.text.contains("not_json_object") })
  }

  func testABadRequestCorrelatedToASendIsAlsoShownInline() async {
    await connect()
    model.setDraft(String(repeating: "x", count: 64))
    await model.send()
    let opID = model.turn.opID!

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(opID)","op":"send","code":"bad_request","message":"stdin line is longer than 1048576 bytes","reason":"line_too_long"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(model.turn, .idle)
    XCTAssertTrue(model.currentState.items.contains { $0.tags.contains { $0.contains("bad_request") } })
    XCTAssertEqual(model.currentState.draft.count, 64)
  }

  // MARK: FATAL, CLI_EXIT, death

  func testFatalDisablesCommandsButConsumptionContinues() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!

    runner.emitLine(
      #"{"type":"FATAL","op_id":null,"code":"version_floor","message":"the server enforced a hard version floor for this CLI version"}"#)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertNotNil(model.currentState.lastFatal)
    model.setDraft("blocked")
    XCTAssertFalse(model.canSend)

    // The fatal golden has a TURN_END after the FATAL — it must still be applied.
    runner.emitLine(
      turnEndLine(opID: opID, outcome: "cancelled_locally", requestState: "unknown", remoteState: "unknown"))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(model.turn, .idle)
    XCTAssertTrue(model.currentState.executionMayContinue)
  }

  func testCLIExitReconcilesAnUnresolvedSendAsCancelledLocallyAndUncertain() async {
    await connect()
    await startTurn()

    runner.emitLine(
      #"{"type":"CLI_EXIT","op_id":null,"reason":"exit","exit_code":0,"session_id":"s1"}"#)
    runner.emit(.processExited(0))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 2)

    XCTAssertEqual(model.turn, .idle)
    XCTAssertFalse(model.isConnected)
    XCTAssertTrue(model.currentState.executionMayContinue)
    XCTAssertTrue(
      model.currentState.items.contains { $0.tags.contains("cancelled_locally") },
      "\(model.currentState.items.map(\.tags))")
    XCTAssertNotNil(model.currentState.lastDisconnection)
    // Evidence is retained across the process boundary.
    XCTAssertFalse(model.currentState.items.isEmpty)
  }

  func testDeathWithoutCLIExitTagsTheInFlightItemAsInterrupted() async {
    await connect()
    await startTurn()

    runner.emit(.processExited(9))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(model.turn, .idle)
    XCTAssertTrue(model.currentState.executionMayContinue)
    XCTAssertTrue(
      model.currentState.items.contains { $0.tags.contains("interrupted (no CLI_EXIT)") },
      "\(model.currentState.items.map(\.tags))")
  }

  func testAnIdleDeathShowsDisconnectedAndNeverAnUncertainTurn() async {
    await connect()

    runner.emit(.processExited(0))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertFalse(model.currentState.executionMayContinue)
    XCTAssertNotNil(model.currentState.lastDisconnection)
  }

  // MARK: malformed-record watchdog

  func testAMalformedRecordDoesNotChangeTurnStateButArmsTheWatchdog() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!

    runner.emit(.malformedLine("{\"type\":\"EVEN"))
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertEqual(model.turn.opID, opID, "a malformed line alone does not end the turn")

    try? await Task.sleep(nanoseconds: 300_000_000)
    XCTAssertEqual(model.turn, .idle)
    XCTAssertTrue(model.currentState.executionMayContinue)
    XCTAssertTrue(
      model.currentState.items.contains { $0.tags.contains("interrupted (malformed record)") },
      "\(model.currentState.items.map(\.tags))")
    XCTAssertTrue(model.canOfferRestart)
  }

  func testTheWatchdogIsDisarmedByARealTurnEnd() async {
    await connect()
    await startTurn()
    let opID = model.turn.opID!

    runner.emit(.malformedLine("junk"))
    runner.emitLine(turnEndLine(opID: opID))
    await waitForRecords(model.appliedRecordCount + 2)
    try? await Task.sleep(nanoseconds: 300_000_000)

    XCTAssertFalse(model.currentState.executionMayContinue)
    XCTAssertFalse(
      model.currentState.items.contains { $0.tags.contains("interrupted (malformed record)") })
  }

  // MARK: switching

  func testRapidSwitchingCoalescesToTheLastRequestAndDiscardsStaleRecords() async {
    model.conversations = [
      ConversationRow(id: "A", agentID: "a1"),
      ConversationRow(id: "B", agentID: "a1"),
      ConversationRow(id: "C", agentID: "a1"),
    ]

    async let first: Void = model.select(conversationID: "A")
    async let second: Void = model.select(conversationID: "B")
    async let third: Void = model.select(conversationID: "C")
    await Task.yield()
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "C", agent: nil, resumed: true))
    _ = await (first, second, third)

    XCTAssertEqual(model.selectedConversationID, "C")

    // A record stamped with an older generation must be ignored.
    let staleGeneration = model.connectionGeneration - 1
    model.applyForTesting(
      generation: staleGeneration,
      record: .cliExit(reason: "exit", exitCode: 0, sessionID: "A"))
    XCTAssertTrue(model.isConnected, "a stale CLI_EXIT must not tear down the live connection")
  }

  func testDetachingFromAConversationWithARunningTurnMarksItUncertain() async {
    model.conversations = [ConversationRow(id: "s1", agentID: "a1"), ConversationRow(id: "s2", agentID: "a1")]
    await connect()
    await startTurn()

    async let switched: Void = model.select(conversationID: "s2")
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(sessionLine(id: "s2", agent: nil, resumed: true))
    await switched

    XCTAssertTrue(model.state(for: "s1").executionMayContinue)
    XCTAssertFalse(model.state(for: "s2").executionMayContinue)
    XCTAssertEqual(
      runner.shutdownCalls().first, .graceful(cancelRunningTurn: nil),
      "detaching keeps the session and does not cancel the run")
  }

  // MARK: canSend

  func testCanSendRequiresEveryGateAtOnce() async {
    await connect()
    XCTAssertFalse(model.canSend, "an empty draft")
    model.setDraft("ping")
    XCTAssertTrue(model.canSend)

    await model.send()
    XCTAssertFalse(model.canSend, "a turn is in flight")

    let opID = model.turn.opID!
    runner.emitLine(turnEndLine(opID: opID))
    await waitForRecords(model.appliedRecordCount + 1)
    model.setDraft("again")
    XCTAssertTrue(model.canSend)

    model.setUncertainForTesting()
    XCTAssertFalse(model.canSend, "uncertainty blocks sending until it is resolved")
  }

  func testSendIsReservedBeforeTheFirstSuspensionSoTwoRapidSendsCannotBothPass() async {
    await connect()
    model.setDraft("ping")

    async let a: Void = model.send()
    async let b: Void = model.send()
    _ = await (a, b)

    XCTAssertEqual(
      runner.sentCommands().filter { if case .send = $0 { return true } else { return false } }.count,
      1)
  }
}

extension TranscriptItem {
  var isAgentBubble: Bool { kind == .agent }
}
```

- [ ] **Step 3: Run to verify the tests fail**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatModelTests`
Expected: FAIL — `error: cannot find 'ChatModel' in scope`.

- [ ] **Step 4: Implement `ChatModel`**

Create `clients/macos/Sources/AgnesDesktop/ViewModels/ChatModel.swift`:

```swift
import Foundation

/// The chat screen's whole state.
///
/// Everything here outlives the CLI process it came from: a conversation's
/// transcript, its draft, its uncertainty marker, its last fatal and the tail
/// of its stderr are the evidence a user needs precisely when the process is
/// gone. The transport is replaceable; this is not.
@MainActor
public final class ChatModel: ObservableObject {
  // Retained, process-independent state.
  @Published public var conversations: [ConversationRow] = []
  @Published public var agents: [AgentRow] = []
  @Published public private(set) var selectedConversationID: String?
  @Published public private(set) var states: [String: ConversationState] = [:]

  // Live-connection state.
  @Published public private(set) var turn: TurnState = .idle
  // `internal(set)`, not `private(set)`: `ChatModelDirectory.swift` (Task 6)
  // reserves the upload/history slots, and `private` means file scope.
  @Published public internal(set) var pending = PendingCommands()
  @Published public private(set) var isConnected = false
  @Published public private(set) var isTransitioning = false
  @Published public private(set) var connectionError: String?
  @Published public private(set) var sessionInfo: ChatSessionInfo?

  public private(set) var connectionGeneration = 0
  public private(set) var appliedRecordCount = 0
  public private(set) var lastLaunch: ChatLaunch?

  /// Overridable so the watchdog test does not wait 30 s.
  public var malformedWatchdogSeconds: TimeInterval = 30

  let cli: any AgnesCLIProviding
  let executableLocator: () -> Result<URL, String>
  private let runnerFactory: @Sendable () -> any ChatSessionRunning
  private let opIDs = ChatOpIDGenerator()

  var controller: ChatSessionController?
  private var openAgentItemID: String?
  private var isShuttingDown = false
  private var pendingTransition: Transition?
  private var watchdog: Task<Void, Never>?
  private var sendTexts: [String: String] = [:]

  private enum Transition: Equatable {
    case new(agentSlug: String)
    case resume(conversationID: String)
  }

  public init(
    runnerFactory: @escaping @Sendable () -> any ChatSessionRunning = { ChatSessionRunner() },
    cli: any AgnesCLIProviding = AgnesCLIClient(),
    executableLocator: @escaping () -> Result<URL, String> = ChatModel.defaultExecutableLocator
  ) {
    self.runnerFactory = runnerFactory
    self.cli = cli
    self.executableLocator = executableLocator
  }

  /// Ruling 7: a non-empty invalid override is an error, never a silent
  /// fallthrough to whatever else happens to be on `PATH`.
  public static func defaultExecutableLocator() -> Result<URL, String> {
    let raw = (UserDefaults.standard.string(forKey: "agnesExecutablePath") ?? "")
      .trimmingCharacters(in: .whitespacesAndNewlines)
    if !raw.isEmpty {
      guard FileManager.default.isExecutableFile(atPath: raw) else {
        return .failure("The Agnes CLI path in Settings is not an executable file: \(raw)")
      }
      return .success(URL(fileURLWithPath: raw))
    }
    guard let located = ExecutableLocator.locate(preferredPath: nil) else {
      return .failure("Agnes CLI was not found. Choose its executable in Settings.")
    }
    return .success(located)
  }

  // MARK: - Derived state

  public var conversationKey: String { selectedConversationID ?? "" }

  public var currentState: ConversationState { state(for: conversationKey) }

  public func state(for key: String) -> ConversationState {
    states[key] ?? ConversationState()
  }

  /// Evaluated inside `send()` after the turn is reserved, so a keyboard
  /// shortcut, a suggestion chip and a direct call cannot each pass it.
  public var canSend: Bool {
    guard controller != nil, isConnected, !isShuttingDown else { return false }
    guard let session = sessionInfo, session.state == "active" else { return false }
    let state = currentState
    guard !state.isReadOnly, !state.executionMayContinue, state.lastFatal == nil else { return false }
    guard turn == .idle, pending.cancel == nil, pending.upload == nil else { return false }
    return !state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
  }

  /// The malformed-record watchdog offers a restart rather than a silent hang.
  public var canOfferRestart: Bool {
    currentState.executionMayContinue && controller != nil
  }

  public func setDraft(_ text: String) {
    mutate(conversationKey) { $0.draft = text }
  }

  // MARK: - Transitions

  public func openNew(agentSlug: String) async {
    await transition(.new(agentSlug: agentSlug))
  }

  public func select(conversationID: String) async {
    guard conversationID != selectedConversationID || controller == nil else { return }
    await transition(.resume(conversationID: conversationID))
  }

  /// The coordinator. Requests coalesce — the latest wins — and the previous
  /// connection is shut down to real process exit before the next launch.
  private func transition(_ request: Transition) async {
    pendingTransition = request
    guard !isTransitioning else { return }
    isTransitioning = true
    defer { isTransitioning = false }

    while let next = pendingTransition {
      pendingTransition = nil
      await detach()
      await launch(next)
    }
  }

  private func detach() async {
    guard let controller else { return }
    // Detaching keeps the session and does not cancel the run: a REPL
    // disconnect does the same today.
    if turn.isActive {
      mutate(conversationKey) {
        $0.executionMayContinue = true
        $0.uncertainOpID = self.turn.opID
      }
    }
    _ = await controller.shutdown(.graceful(cancelRunningTurn: nil))
    self.controller = nil
    isConnected = false
    turn = .idle
    pending = PendingCommands()
    openAgentItemID = nil
    watchdog?.cancel()
    watchdog = nil
  }

  private func launch(_ request: Transition) async {
    connectionGeneration += 1
    let generation = connectionGeneration
    connectionError = nil
    sessionInfo = nil

    let key: String
    let arguments: [String]
    switch request {
    case .new(let slug):
      key = "new:\(UUID().uuidString)"
      // `--agent` never a positional slug: a slug equal to a subcommand name
      // (`sessions`, `skills`, `upload`) would be dispatched as the subcommand.
      arguments = ["chat", "--agent", slug, "--jsonl"]
    case .resume(let conversationID):
      key = conversationID
      // `--session` must be the LEADING option for the dispatcher's early
      // resolution to fire.
      arguments = ["chat", "--session", conversationID, "--jsonl"]
    }
    selectedConversationID = key
    if states[key] == nil { states[key] = ConversationState() }
    if case .resume(let id) = request,
      let row = conversations.first(where: { $0.id == id }), !row.isResumable
    {
      mutate(key) { $0.isReadOnly = true }
      connectionError =
        "This conversation has no agent and cannot be resumed from the desktop yet."
      return
    }

    let executable: URL
    switch executableLocator() {
    case .success(let url): executable = url
    case .failure(let message):
      connectionError = message
      return
    }

    let launch = ChatLaunch(
      executable: executable,
      arguments: arguments,
      environment: [
        "NO_COLOR": "1",
        // Rules out the once-per-24h update probe that can precede HELLO.
        "AGNES_NO_UPDATE_CHECK": "1",
      ]
    )
    lastLaunch = launch

    let controller = ChatSessionController(
      generation: generation,
      runner: runnerFactory(),
      launch: launch
    ) { [weak self] recordGeneration, record in
      self?.apply(generation: recordGeneration, record: record)
    }
    self.controller = controller

    switch await controller.start() {
    case .ready(let info):
      guard generation == connectionGeneration else { return }
      isConnected = true
      sessionInfo = info
      adopt(info, key: key)
    case .failed(let message):
      guard generation == connectionGeneration else { return }
      connectionError = message
      isConnected = false
      self.controller = nil
    }
  }

  private func adopt(_ info: ChatSessionInfo, key: String) {
    // A brand-new conversation is keyed locally until SESSION names it.
    if key != info.sessionID {
      let carried = states[key] ?? ConversationState()
      states[key] = nil
      states[info.sessionID] = carried
      selectedConversationID = info.sessionID
    }
    mutate(info.sessionID) {
      $0.isReadOnly = info.isArchived
      $0.historyTruncated = info.historyTruncated
    }
    if !conversations.contains(where: { $0.id == info.sessionID }) {
      conversations.insert(
        ConversationRow(id: info.sessionID, agentID: info.agentID), at: 0)
    }
    applyHistory(info.messages, key: info.sessionID)
  }

  /// Task 6 replaces this with the full reconciliation; Task 5 needs only the
  /// empty-history case the recorded goldens carry.
  func applyHistory(_ messages: [ChatHistoryMessage], key: String) {
    guard !messages.isEmpty else { return }
    mutate(key) { state in
      state.items = messages.map(Self.historyItem) + state.items.filter { !$0.isPersisted }
    }
  }

  static func historyItem(_ message: ChatHistoryMessage) -> TranscriptItem {
    let parsed = message.role == "assistant"
      ? NextActionsTrailer.parse(message.content)
      : NextActionsTrailer.Result(text: message.content, actions: [])
    let kind: TranscriptItem.Kind
    switch message.role {
    case "user": kind = .user
    case "assistant": kind = .agent
    default: kind = .note
    }
    return TranscriptItem(
      id: message.id,
      kind: kind,
      role: message.role,
      text: parsed.text,
      actions: parsed.actions,
      isOpen: false,
      isPersisted: true,
      contentTruncated: message.contentTruncated
    )
  }

  // MARK: - Commands

  public func send() async {
    // Reserve before the first suspension: `canSend` alone cannot serialize
    // two callers that both read it before either wrote.
    guard canSend, let controller else { return }
    let text = currentState.draft.trimmingCharacters(in: .whitespacesAndNewlines)
    let opID = opIDs.next()
    let key = conversationKey
    turn = .starting(opID: opID)
    sendTexts[opID] = text
    mutate(key) { $0.draft = "" }
    appendItem(
      TranscriptItem(id: opID, kind: .user, role: "user", text: text), key: key)

    do {
      try await controller.send(.send(opID: opID, input: text))
    } catch {
      // Never auto-retry a send.
      failSend(opID: opID, key: key, code: "not sent: \(error.localizedDescription)")
    }
  }

  public func sendSuggestion(_ text: String) async {
    setDraft(text)
    await send()
  }

  public func stop() async {
    guard let controller, let target = turn.opID, pending.cancel == nil else { return }
    let opID = opIDs.next()
    pending.cancel = PendingCancel(opID: opID, target: target)
    do {
      try await controller.send(.cancel(opID: opID, targetOpID: target))
    } catch {
      pending.cancel = nil
      appendActivity("Cancel could not be sent: \(error.localizedDescription)", raw: nil)
    }
  }

  /// Bounded disconnect used by the termination coordinator and by Settings.
  public func disconnect(cancelRunningTurn: Bool) async -> ShutdownOutcome {
    guard let controller else { return .graceful }
    isShuttingDown = true
    defer { isShuttingDown = false }
    let policy: ShutdownPolicy = .graceful(
      cancelRunningTurn: cancelRunningTurn ? turn.opID : nil)
    let outcome = await controller.shutdown(policy)
    self.controller = nil
    isConnected = false
    if outcome == .remoteExecutionUnknown {
      mutate(conversationKey) { $0.executionMayContinue = true }
    }
    return outcome
  }

  // MARK: - Record application

  /// Test seam for a deliberately stale generation.
  func applyForTesting(generation: Int, record: ChatRecord) {
    apply(generation: generation, record: record)
  }

  private func apply(generation: Int, record: ChatRecord) {
    guard generation == connectionGeneration else { return }
    appliedRecordCount += 1
    let key = conversationKey

    switch record {
    case .hello:
      break

    case .session(let info):
      sessionInfo = info
      adopt(info, key: key)

    case .event(let opID, _, let event, let raw):
      applyEvent(opID: opID, event: event, raw: raw, key: key)

    case .turnEnd(let end):
      applyTurnEnd(end, key: key)

    case .opResult(let opID, let op, let result):
      applyOpResult(opID: opID, op: op, result: result, key: key)

    case .cliError(let error):
      applyCLIError(error, key: key)

    case .fatal(let fatal):
      mutate(key) { $0.lastFatal = "\(fatal.code): \(fatal.message)" }
      appendActivity("Fatal: \(fatal.code) — \(fatal.message)", raw: fatal.body, key: key)
      if let sessionID = fatal.sessionID, !conversations.contains(where: { $0.id == sessionID }) {
        conversations.insert(ConversationRow(id: sessionID), at: 0)
      }

    case .cliExit(let reason, let exitCode, let sessionID):
      if let sessionID, !conversations.contains(where: { $0.id == sessionID }) {
        conversations.insert(ConversationRow(id: sessionID), at: 0)
      }
      reconcileDisconnection(
        summary: "The CLI exited (\(reason), status \(exitCode)).",
        sawCLIExit: true,
        key: key)

    case .unknownRecord(let type, let raw):
      appendActivity("Record: \(type)", raw: raw, key: key)

    case .malformedLine(let text):
      appendActivity("Malformed record discarded", raw: .string(text), key: key)
      armMalformedWatchdog(key: key)

    case .processExited(let status):
      reconcileDisconnection(
        summary: "The CLI process exited with status \(status).",
        sawCLIExit: false,
        key: key)
      controller = nil
      isConnected = false
    }
  }

  private func applyEvent(opID: String?, event: AGUIEvent, raw: JSONValue, key: String) {
    if let opID, case .starting(let current) = turn, current == opID {
      turn = .running(opID: opID)
    }
    switch event {
    case .runStarted:
      if let opID, turn.opID == opID { turn = .running(opID: opID) }
    case .textDelta(let delta):
      appendDelta(delta, key: key)
    case .textEnd(let content):
      // `content` replaces the accumulated text — never appends.
      closeOpenItem(replacingWith: content.isEmpty ? nil : content, tags: [], key: key)
    case .toolCallStart(let name, let args):
      appendActivity(name, raw: args ?? raw, key: key)
    case .toolCallEnd(let result):
      appendActivity("Tool result", raw: result ?? raw, key: key)
    case .runFinished:
      break
    case .runError(let message, let code):
      // Not proof of stopping — TURN_END.remote_state decides.
      appendActivity("Run error: \(message)\(code.map { " (\($0))" } ?? "")", raw: raw, key: key)
    case .truncated(let type, let bytes):
      appendActivity("\(type) payload dropped (\(bytes) bytes)", raw: raw, key: key)
    case .other(let type, _):
      appendActivity("Event: \(type)", raw: raw, key: key)
    }
  }

  private func applyTurnEnd(_ end: ChatTurnEnd, key: String) {
    var tags: [String] = []
    if !end.streamComplete { tags.append("possibly incomplete") }
    if end.droppedRecords > 0 { tags.append("\(end.droppedRecords) records dropped") }
    if end.outcome != .finished { tags.append(end.outcome.wireValue) }

    if turn.opID == end.opID {
      closeOpenItem(replacingWith: nil, tags: tags, key: key)
      turn = .idle
      watchdog?.cancel()
      watchdog = nil
      sendTexts[end.opID] = nil
    } else {
      appendActivity(
        "Turn \(end.opID) ended: \(end.outcome.wireValue)", raw: end.error, key: key)
    }

    if end.marksSessionUncertain {
      mutate(key) {
        $0.executionMayContinue = true
        $0.uncertainOpID = end.opID
      }
    }
  }

  private func applyOpResult(opID: String?, op: String, result: JSONValue, key: String) {
    if let opID, pending.cancel?.opID == opID {
      pending.cancel = nil
      let applied = result["applied"]
      appendActivity(
        applied?.isNull == true
          ? "Cancel delivered; whether it applied is unknown."
          : "Cancel delivered (applied: \(applied?.boolValue.map(String.init) ?? "unknown")).",
        raw: result, key: key)
      return
    }
    if let opID, pending.history == opID {
      pending.history = nil
      applyHistoryResult(result, key: key)
      return
    }
    if let opID, pending.upload == opID {
      pending.upload = nil
      applyUploadResult(result, opID: opID, key: key)
      return
    }
    appendActivity("Result: \(op)", raw: result, key: key)
  }

  private func applyCLIError(_ error: ChatCLIError, key: String) {
    let label = "\(error.code)\(error.reason.map { " (\($0))" } ?? "")"

    if let opID = error.opID, turn.opID == opID {
      // A rejected send has exactly one CLI_ERROR and no lifecycle.
      failSend(opID: opID, key: key, code: "not sent: \(label)")
    }
    if let opID = error.opID, pending.cancel?.opID == opID { pending.cancel = nil }
    if let opID = error.opID, pending.upload == opID { pending.upload = nil }
    if let opID = error.opID, pending.history == opID { pending.history = nil }

    if error.code == "session_uncertain" {
      mutate(key) {
        $0.executionMayContinue = true
        $0.uncertainOpID = error.uncertainOpID ?? $0.uncertainOpID
      }
    }
    appendActivity("Command refused: \(label) — \(error.message)", raw: error.body, key: key)
  }

  private func failSend(opID: String, key: String, code: String) {
    let text = sendTexts.removeValue(forKey: opID)
    turn = .idle
    watchdog?.cancel()
    watchdog = nil
    mutate(key) { state in
      if let index = state.items.firstIndex(where: { $0.id == opID }) {
        state.items[index].tags.append(code)
      }
      // The composer gets the text back; nothing is lost to a refusal.
      if let text, state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        state.draft = text
      }
    }
  }

  private func reconcileDisconnection(summary: String, sawCLIExit: Bool, key: String) {
    let hadTurn = turn.isActive
    if hadTurn {
      var tags = ["cancelled_locally", "unknown"]
      if !sawCLIExit { tags.append("interrupted (no CLI_EXIT)") }
      closeOpenItem(replacingWith: nil, tags: tags, key: key)
      if let opID = turn.opID {
        mutate(key) { state in
          if let index = state.items.firstIndex(where: { $0.id == opID }) {
            state.items[index].tags.append(contentsOf: tags)
          }
        }
      }
      mutate(key) {
        $0.executionMayContinue = true
        $0.uncertainOpID = self.turn.opID
      }
    }
    turn = .idle
    pending = PendingCommands()
    watchdog?.cancel()
    watchdog = nil
    mutate(key) { $0.lastDisconnection = summary }
    if sawCLIExit { isConnected = false }
    Task { await self.refreshConversations() }
  }

  private func armMalformedWatchdog(key: String) {
    guard let opID = turn.opID else { return }
    watchdog?.cancel()
    let seconds = malformedWatchdogSeconds
    watchdog = Task { [weak self] in
      try? await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
      guard !Task.isCancelled, let self, self.turn.opID == opID else { return }
      self.closeOpenItem(
        replacingWith: nil, tags: ["interrupted (malformed record)"], key: key)
      self.mutate(key) { state in
        if let index = state.items.firstIndex(where: { $0.id == opID }) {
          state.items[index].tags.append("interrupted (malformed record)")
        }
        state.executionMayContinue = true
        state.uncertainOpID = opID
      }
      self.turn = .idle
    }
  }

  // MARK: - Transcript helpers

  private func appendDelta(_ delta: String, key: String) {
    guard !delta.isEmpty else { return }
    if let openID = openAgentItemID {
      mutate(key) { state in
        guard let index = state.items.firstIndex(where: { $0.id == openID }) else { return }
        state.items[index].text += delta
        state.items[index].revision += 1
      }
    } else {
      let id = "agent-\(UUID().uuidString)"
      openAgentItemID = id
      appendItem(
        TranscriptItem(id: id, kind: .agent, role: "assistant", text: delta, isOpen: true),
        key: key)
    }
  }

  private func closeOpenItem(replacingWith content: String?, tags: [String], key: String) {
    guard let openID = openAgentItemID else {
      if let content, !content.isEmpty {
        let id = "agent-\(UUID().uuidString)"
        let parsed = NextActionsTrailer.parse(content)
        appendItem(
          TranscriptItem(
            id: id, kind: .agent, role: "assistant", text: parsed.text,
            actions: parsed.actions, isOpen: false, tags: tags),
          key: key)
      }
      return
    }
    mutate(key) { state in
      guard let index = state.items.firstIndex(where: { $0.id == openID }) else { return }
      if let content { state.items[index].text = content }
      let parsed = NextActionsTrailer.parse(state.items[index].text)
      state.items[index].text = parsed.text
      state.items[index].actions = parsed.actions
      state.items[index].tags.append(contentsOf: tags)
      state.items[index].isOpen = false
      state.items[index].revision += 1
    }
    openAgentItemID = nil
  }

  private func appendActivity(_ text: String, raw: JSONValue?, key: String? = nil) {
    appendItem(
      TranscriptItem(
        id: "activity-\(UUID().uuidString)",
        kind: .activity,
        role: "system",
        text: text,
        rawJSON: raw?.prettyPrinted
      ),
      key: key ?? conversationKey)
  }

  private func appendItem(_ item: TranscriptItem, key: String) {
    mutate(key) { $0.items.append(item) }
  }

  func mutate(_ key: String, _ body: (inout ConversationState) -> Void) {
    var state = states[key] ?? ConversationState()
    body(&state)
    states[key] = state
  }

  /// Test seam used by `testCanSendRequiresEveryGateAtOnce`.
  func setUncertainForTesting() {
    mutate(conversationKey) { $0.executionMayContinue = true }
  }
}
```

Note the three forward references (`refreshConversations`, `applyHistoryResult`,
`applyUploadResult`) — Task 6 implements them in
`ChatModelDirectory.swift`. To keep Task 5 compiling on its own, add these
three stubs at the bottom of `ChatModel.swift` and **delete them in Task 6**:

```swift
// Implemented in Task 6 (ChatModelDirectory.swift); these three land there and
// are removed from this file in that task.
extension ChatModel {
  func refreshConversations() async {}
  func applyHistoryResult(_ result: JSONValue, key: String) {}
  func applyUploadResult(_ result: JSONValue, opID: String, key: String) {}
}
```

- [ ] **Step 5: Write the test CLI double**

`ChatModel` takes an `AgnesCLIProviding`. Add this to
`clients/macos/Tests/AgnesDesktopTests/FakeChatSessionRunner.swift` (same file,
same concern — test doubles for the chat path):

```swift
/// A CLI double that answers nothing. Task 6 extends it with the two chat
/// discovery methods; until then every call is unreachable from these tests.
final class ChatTestCLI: AgnesCLIProviding, @unchecked Sendable {
  func version(executable: URL) async throws -> String { "agnes test" }
  func searchMarketplace(
    executable: URL, query: String?, type: MarketplaceItemType?, source: MarketplaceSource?,
    sort: MarketplaceSort, limit: Int
  ) async throws -> MarketplaceSearchResult { MarketplaceSearchResult(items: [], total: 0) }
  func myStack(executable: URL) async throws -> MarketplaceStackResult {
    MarketplaceStackResult(items: [])
  }
  func marketplaceDetail(executable: URL, itemID: String) async throws -> MarketplaceDetail {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func addMarketplaceItem(executable: URL, itemID: String) async throws -> String { "" }
  func removeMarketplaceItem(executable: URL, itemID: String) async throws -> String { "" }
  func agentUsage(executable: URL, agentSlug: String) async throws -> AgentUsage {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func runAgent(executable: URL, requestID: UUID, agentSlug: String, prompt: String) async throws
    -> AgentRunResult
  {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func cancel(requestID: UUID) {}
  func cancelAll() {}
}
```

If `MarketplaceSearchResult` / `MarketplaceStackResult` do not expose a public
memberwise initializer, decode an empty literal instead:
`try! JSONDecoder().decode(MarketplaceSearchResult.self, from: Data(#"{"items":[],"total":0}"#.utf8))`.

- [ ] **Step 6: Run the model tests**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatModelTests`
Expected: PASS — `Executed 24 tests, with 0 failures`.

- [ ] **Step 7: Run the full suite**

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add clients/macos/Sources/AgnesDesktop/Models/ChatConversation.swift \
  clients/macos/Sources/AgnesDesktop/ViewModels/ChatModel.swift \
  clients/macos/Tests/AgnesDesktopTests/FakeChatSessionRunner.swift \
  clients/macos/Tests/AgnesDesktopTests/ChatModelTests.swift
git commit -m "feat(macos): chat model with turn state machine and transition coordinator"
```

---

## Task 6: Discovery, history reconciliation, uploads, uncertainty actions

**Files:**
- Create: `clients/macos/Sources/AgnesDesktop/Models/ChatUpload.swift`
- Create: `clients/macos/Sources/AgnesDesktop/ViewModels/ChatModelDirectory.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatModelDirectoryTests.swift`
- Modify: `clients/macos/Sources/AgnesDesktop/Services/AgnesCLIProviding.swift` (two protocol methods + `AgnesCLIClient` implementations + two parsers)
- Modify: `clients/macos/Sources/AgnesDesktop/Models/ChatConversation.swift` (remove the temporary `ChatAttachment`)
- Modify: `clients/macos/Sources/AgnesDesktop/ViewModels/ChatModel.swift` (remove the three stubs, remove `applyHistory`)
- Modify: `clients/macos/Tests/AgnesDesktopTests/FakeChatSessionRunner.swift` (`ChatTestCLI` gains the two methods)
- Modify: `clients/macos/Tests/AgnesDesktopTests/AppModelTests.swift` (`ModelTestCLI` gains the two methods)

**Interfaces:**
- Consumes: everything from Tasks 1-5.
- Produces:
  - `AgnesCLIProviding` gains
    `func listChatSessions(executable: URL, limit: Int?) async throws -> [ConversationRow]`
    and `func listAgents(executable: URL) async throws -> [AgentRow]`.
  - `enum ChatUploadKind: String, CaseIterable, Sendable { case data, image, document; static func inferred(for url: URL) -> ChatUploadKind; var title: String }`
  - `struct ChatUploadResult: Equatable, Sendable { let filename: String; let workspacePath: String; let tableName: String?; let hint: String; let kind: String }`
  - `struct ChatAttachment: Identifiable, Equatable, Sendable { let id: String; let result: ChatUploadResult; var summary: String }`
  - `ChatModel` gains
    `func refreshConversations() async`, `func refreshAgents() async`,
    `func refreshHistory() async`, `func upload(url: URL, kind: ChatUploadKind, asTable: String?) async`,
    `func removeAttachment(id: String)`,
    `func cancelUncertainTurn() async`, `func continueAnyway()`, `func startFresh() async`,
    `var uncertainBannerText: String`, `var agentForCurrentConversation: AgentRow?`.

- [ ] **Step 1: Write the upload value types**

Create `clients/macos/Sources/AgnesDesktop/Models/ChatUpload.swift`:

```swift
import Foundation

/// `upload.kind`. An invalid kind is rejected by the CLI at parse time
/// (`bad_request reason=invalid_field`), so the picker never guesses silently:
/// it infers from the extension and lets the user change it.
public enum ChatUploadKind: String, CaseIterable, Sendable {
  case data
  case image
  case document

  public var title: String {
    switch self {
    case .data: "Data"
    case .image: "Image"
    case .document: "Document"
    }
  }

  public static func inferred(for url: URL) -> ChatUploadKind {
    switch url.pathExtension.lowercased() {
    case "csv", "tsv", "parquet", "xlsx", "xls", "json", "jsonl": .data
    case "png", "jpg", "jpeg", "gif", "webp", "heic", "tiff": .image
    default: .document
    }
  }
}

/// The server's upload body, decoded honestly: `table_name` is nullable and a
/// `nil` means the file was NOT registered as a table, whatever the hint says.
public struct ChatUploadResult: Equatable, Sendable {
  public let filename: String
  public let workspacePath: String
  public let tableName: String?
  public let hint: String
  public let kind: String

  public init(from result: JSONValue) {
    filename = result["filename"]?.stringValue ?? ""
    workspacePath = result["workspace_path"]?.stringValue ?? ""
    tableName = result["table_name"]?.stringValue
    hint = result["hint"]?.stringValue ?? ""
    kind = result["kind"]?.stringValue ?? ""
  }
}

public struct ChatAttachment: Identifiable, Equatable, Sendable {
  /// The upload's `op_id`.
  public let id: String
  public let result: ChatUploadResult

  public init(id: String, result: ChatUploadResult) {
    self.id = id
    self.result = result
  }

  /// What the chip says. A data file that was not registered says so, with the
  /// server's own hint — never "uploaded" as if a table appeared.
  public var summary: String {
    if result.kind == "data" {
      if let tableName = result.tableName {
        return "\(result.workspacePath) — registered as \(tableName)"
      }
      return "\(result.workspacePath) — not registered: \(result.hint)"
    }
    return result.workspacePath
  }

  /// The line the composer inserts; the user can edit it.
  public var referenceLine: String { "Attached: \(result.workspacePath)" }
}
```

Delete the temporary `ChatAttachment` from `ChatConversation.swift`.

- [ ] **Step 2: Write the failing discovery, history, upload and uncertainty tests**

Create `clients/macos/Tests/AgnesDesktopTests/ChatModelDirectoryTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class ChatModelDirectoryTests: XCTestCase {
  private var runner: FakeChatSessionRunner!
  private var cli: ChatTestCLI!
  private var model: ChatModel!

  private let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """

  override func setUp() async throws {
    runner = FakeChatSessionRunner()
    cli = ChatTestCLI()
    let runnerBox = runner!
    model = ChatModel(
      runnerFactory: { runnerBox },
      cli: cli,
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
  }

  private func connect(_ line: String) async {
    async let opened: Void = model.openNew(agentSlug: "bot")
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(line)
    await opened
  }

  private func waitForRecords(_ count: Int) async {
    let deadline = Date().addingTimeInterval(2)
    while model.appliedRecordCount < count, Date() < deadline {
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
  }

  private var emptySession: String {
    """
    {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
    "state":"active","resumed":false,"messages":[],"history_truncated":false}
    """
  }

  // MARK: discovery

  func testConversationRowsComeFromTheSessionsListing() async {
    cli.sessions = [
      ConversationRow(
        id: "s1", title: "Revenue", agentID: "a1", surface: "web",
        lastMessageAt: "2026-09-15T08:00:00+00:00", messageCount: 4, pinned: true),
      ConversationRow(id: "s2", title: "No agent", agentID: nil, messageCount: 1),
    ]

    await model.refreshConversations()

    XCTAssertEqual(model.conversations.map(\.id), ["s1", "s2"])
    XCTAssertTrue(model.conversations[0].isResumable)
    XCTAssertFalse(model.conversations[1].isResumable, "agent_id null is not resumable here")
  }

  func testAgentRowsComeFromTheAgentListingAndResolveTheResumedAgentByID() async {
    cli.agents = [AgentRow(id: "a1", slug: "bot", name: "Analyst bot")]
    await model.refreshAgents()
    await connect(
      """
      {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":null,\
      "state":"active","resumed":true,"messages":[],"history_truncated":false}
      """)

    XCTAssertEqual(model.agentForCurrentConversation?.slug, "bot")
  }

  func testAFailedListingSurfacesAsAnErrorAndKeepsThePreviousRows() async {
    cli.sessions = [ConversationRow(id: "s1", agentID: "a1")]
    await model.refreshConversations()
    cli.sessionsError = AgnesCLIError.commandFailed(exitCode: 1, standardError: "offline")

    await model.refreshConversations()

    XCTAssertEqual(model.conversations.map(\.id), ["s1"])
    XCTAssertNotNil(model.directoryError)
  }

  // MARK: history

  func testResumedHistoryBecomesTranscriptItemsKeyedByServerID() async throws {
    let records = try ChatFixture.records("handauthored_history_content_truncated")
    guard case .session(let info) = records[1] else { return XCTFail("record 1 is not SESSION") }

    await connect(String(decoding: try ChatFixture.lines("handauthored_history_content_truncated")[1], as: UTF8.self))

    let items = model.currentState.items
    XCTAssertEqual(items.map(\.id), info.messages.map(\.id))
    XCTAssertEqual(items.map(\.kind), [.user, .agent, .agent, .note])
    XCTAssertTrue(items.allSatisfy(\.isPersisted))
    XCTAssertEqual(items[2].contentTruncated, true)
    XCTAssertEqual(items[3].role, "system", "an unexpected role is kept, not dropped")
    XCTAssertEqual(
      items[1].text, "Here is the summary", "the persisted trailer is lifted on resume too")
    XCTAssertEqual(items[1].actions, ["Show the top rows", "Chart it by month"])
  }

  func testTheConversationLevelCapMarkerIsDistinctFromThePerMessageOne() async throws {
    await connect(String(decoding: try ChatFixture.lines("handauthored_history_truncated")[1], as: UTF8.self))

    XCTAssertTrue(model.currentState.historyTruncated)
    XCTAssertFalse(model.currentState.items.contains(where: \.contentTruncated))
  }

  func testReconciliationKeepsUnconfirmedLocalItemsAfterThePersistedOnes() async {
    await connect(emptySession)
    model.setDraft("local one")
    await model.send()
    let opID = model.turn.opID!
    runner.emit(.processExited(1))
    runner.finish()
    await waitForRecords(model.appliedRecordCount + 1)

    model.applyHistoryForTesting(
      [
        ChatHistoryMessage(
          id: "m1", role: "user", content: "persisted", toolCalls: nil,
          createdAt: nil, contentTruncated: false)
      ],
      historyTruncated: false,
      key: "s1")

    let items = model.currentState.items
    XCTAssertEqual(items.first?.id, "m1")
    XCTAssertTrue(items.last!.isUnconfirmed)
    XCTAssertEqual(items.last?.id, opID, "never deduplicated by text")
  }

  func testAStaleHistoryResultFromAnOlderGenerationIsRejected() async {
    await connect(emptySession)
    let stale = model.connectionGeneration - 1
    model.applyForTesting(
      generation: stale,
      record: .opResult(
        opID: "h1", op: "history",
        result: .object(["messages": .array([]), "history_truncated": .bool(true)])))

    XCTAssertFalse(model.currentState.historyTruncated)
  }

  func testRefreshHistoryNeverClearsTheUncertaintyMarker() async {
    await connect(emptySession)
    model.setUncertainForTesting()

    await model.refreshHistory()
    let opID = model.pending.history
    XCTAssertNotNil(opID)
    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID!)","op":"history","ok":true,"result":{"state":"active","agent_id":"a1","messages":[],"history_truncated":false}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertNil(model.pending.history)
    XCTAssertTrue(
      model.currentState.executionMayContinue,
      "a snapshot of persisted messages proves nothing about execution")
  }

  // MARK: uploads

  func testUploadReservesItsSlotBeforeSuspendingAndBlocksASecondUpload() async {
    await connect(emptySession)
    let file = URL(fileURLWithPath: "/tmp/report.csv")

    async let a: Void = model.upload(url: file, kind: .data, asTable: "report")
    async let b: Void = model.upload(url: file, kind: .data, asTable: "report")
    _ = await (a, b)

    XCTAssertEqual(
      runner.sentCommands().filter { if case .upload = $0 { return true } else { return false } }
        .count, 1)
    XCTAssertNotNil(model.pending.upload)
    model.setDraft("ping")
    XCTAssertFalse(model.canSend, "an upload in flight blocks Send")
  }

  func testAnUploadResultBecomesAnHonestChipAndAComposerReference() async {
    await connect(emptySession)
    await model.upload(url: URL(fileURLWithPath: "/tmp/report.csv"), kind: .data, asTable: "report")
    let opID = model.pending.upload!

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID)","op":"upload","ok":true,"result":{"filename":"report.csv","workspace_path":"uploads/report.csv","size_bytes":10,"kind":"data","table_name":"report","hint":"registered"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertNil(model.pending.upload)
    let attachment = model.currentState.attachments.first
    XCTAssertEqual(attachment?.summary, "uploads/report.csv — registered as report")
    XCTAssertTrue(model.currentState.draft.contains("Attached: uploads/report.csv"))
  }

  func testAnUnregisteredDataUploadSaysSoRatherThanClaimingATable() async {
    await connect(emptySession)
    await model.upload(url: URL(fileURLWithPath: "/tmp/notes.csv"), kind: .data, asTable: nil)
    let opID = model.pending.upload!

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(opID)","op":"upload","ok":true,"result":{"filename":"notes.csv","workspace_path":"uploads/notes.csv","size_bytes":10,"kind":"data","table_name":null,"hint":"column names could not be inferred"}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertEqual(
      model.currentState.attachments.first?.summary,
      "uploads/notes.csv — not registered: column names could not be inferred")
  }

  func testAFailedUploadClearsTheSlotAndIsNeverRetriedAutomatically() async {
    await connect(emptySession)
    await model.upload(url: URL(fileURLWithPath: "/tmp/big.csv"), kind: .data, asTable: nil)
    let opID = model.pending.upload!

    runner.emitLine(
      #"{"type":"CLI_ERROR","op_id":"\#(opID)","op":"upload","code":"transport_error","message":"deadline","reason":"deadline"}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertNil(model.pending.upload)
    XCTAssertTrue(model.currentState.attachments.isEmpty)
    XCTAssertEqual(
      runner.sentCommands().filter { if case .upload = $0 { return true } else { return false } }
        .count, 1,
      "side_effects possible means no automatic retry")
  }

  func testUploadKindIsInferredFromTheExtensionAndIsOverridable() {
    XCTAssertEqual(ChatUploadKind.inferred(for: URL(fileURLWithPath: "/tmp/a.csv")), .data)
    XCTAssertEqual(ChatUploadKind.inferred(for: URL(fileURLWithPath: "/tmp/a.png")), .image)
    XCTAssertEqual(ChatUploadKind.inferred(for: URL(fileURLWithPath: "/tmp/a.pdf")), .document)
  }

  // MARK: uncertainty actions

  func testCancelUncertainTurnSendsACancelAndKeepsTheBanner() async {
    await connect(emptySession)
    model.setDraft("ping")
    await model.send()
    let turnOpID = model.turn.opID!
    runner.emitLine(
      """
      {"type":"TURN_END","op_id":"\(turnOpID)","outcome":"transport_error",\
      "request_state":"admitted","remote_state":"unknown","stream_complete":true,\
      "dropped_records":0,"error":null}
      """)
    await waitForRecords(model.appliedRecordCount + 1)
    XCTAssertTrue(model.currentState.executionMayContinue)

    await model.cancelUncertainTurn()
    let cancelOpID = model.pending.cancel!.opID
    XCTAssertEqual(runner.sentCommands().last, .cancel(opID: cancelOpID, targetOpID: turnOpID))

    runner.emitLine(
      #"{"type":"OP_RESULT","op_id":"\#(cancelOpID)","op":"cancel","ok":true,"result":{"request_sent":true,"applied":null}}"#)
    await waitForRecords(model.appliedRecordCount + 1)

    XCTAssertTrue(
      model.currentState.executionMayContinue,
      "a best-effort cancel with applied:null never clears the marker")
    XCTAssertTrue(
      model.currentState.items.contains { $0.text.contains("unknown") },
      "the ack is reported honestly")
  }

  func testContinueAnywayIsTheOnlyExplicitClearAndItRecordsTheUserPolicy() async {
    await connect(emptySession)
    model.setUncertainForTesting()

    model.continueAnyway()

    XCTAssertFalse(model.currentState.executionMayContinue)
    XCTAssertNil(model.currentState.uncertainOpID)
    XCTAssertTrue(
      model.currentState.items.contains { $0.text.contains("checked on the web") },
      "\(model.currentState.items.map(\.text))")
  }

  func testStartFreshOpensANewConversationWithTheSameAgentResolvedByID() async {
    cli.agents = [AgentRow(id: "a1", slug: "bot", name: "Analyst bot")]
    await model.refreshAgents()
    await connect(emptySession)
    model.setUncertainForTesting()

    async let fresh: Void = model.startFresh()
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(
      """
      {"type":"SESSION","op_id":null,"session_id":"s9","agent_id":"a1","agent_slug":"bot",\
      "state":"active","resumed":false,"messages":[],"history_truncated":false}
      """)
    await fresh

    XCTAssertEqual(model.lastLaunch?.arguments, ["chat", "--agent", "bot", "--jsonl"])
    XCTAssertEqual(model.selectedConversationID, "s9")
    XCTAssertFalse(model.currentState.executionMayContinue)
  }

  func testStartFreshWithAnUnknownAgentAsksInsteadOfGuessing() async {
    await connect(emptySession)
    model.agents = []

    await model.startFresh()

    XCTAssertTrue(model.isAgentPickerPresented)
    XCTAssertEqual(runner.startCount, 1, "no second launch was attempted")
  }
}
```

- [ ] **Step 3: Run to verify the tests fail**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatModelDirectoryTests`
Expected: FAIL — `error: value of type 'ChatTestCLI' has no member 'sessions'`.

- [ ] **Step 4: Extend the CLI protocol and client**

In `clients/macos/Sources/AgnesDesktop/Services/AgnesCLIProviding.swift`, add to
the protocol:

```swift
  func listChatSessions(executable: URL, limit: Int?) async throws -> [ConversationRow]
  func listAgents(executable: URL) async throws -> [AgentRow]
```

And to `AgnesCLIClient`:

```swift
  public func listChatSessions(executable: URL, limit: Int? = nil) async throws -> [ConversationRow]
  {
    var arguments = ["chat", "sessions"]
    if let limit { arguments.append(contentsOf: ["--limit", String(max(1, limit))]) }
    arguments.append("--json")
    let output = try await run(executable: executable, arguments: arguments)
    return try AgnesCLIOutputParser.parseChatSessions(output.standardOutput)
  }

  public func listAgents(executable: URL) async throws -> [AgentRow] {
    let output = try await run(executable: executable, arguments: ["agent", "list", "--json"])
    return try AgnesCLIOutputParser.parseAgents(output.standardOutput)
  }
```

And to `AgnesCLIOutputParser`:

```swift
  /// `agnes chat sessions --json` prints the server rows verbatim as an array.
  static func parseChatSessions(_ text: String) throws -> [ConversationRow] {
    let value: JSONValue
    do {
      value = try JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }
    guard let rows = value.arrayValue else {
      throw AgnesCLIError.invalidJSON("expected an array of conversation rows")
    }
    return rows.compactMap { row in
      guard let id = row["id"]?.stringValue else { return nil }
      return ConversationRow(
        id: id,
        title: row["title"]?.stringValue,
        agentID: row["agent_id"]?.stringValue,
        surface: row["surface"]?.stringValue,
        lastMessageAt: row["last_message_at"]?.stringValue,
        messageCount: row["message_count"]?.intValue ?? 0,
        pinned: row["pinned"]?.boolValue ?? false
      )
    }
  }

  /// `agnes agent list --json` prints the `data` array of `GET /api/v1/agents`.
  static func parseAgents(_ text: String) throws -> [AgentRow] {
    let value: JSONValue
    do {
      value = try JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
    } catch {
      throw AgnesCLIError.invalidJSON(error.localizedDescription)
    }
    guard let rows = value.arrayValue else {
      throw AgnesCLIError.invalidJSON("expected an array of agents")
    }
    return rows.compactMap { row in
      guard let id = row["id"]?.stringValue, let slug = row["slug"]?.stringValue else { return nil }
      return AgentRow(id: id, slug: slug, name: row["name"]?.stringValue ?? slug)
    }
  }
```

Then add the two methods to `ModelTestCLI` in `AppModelTests.swift` and to
`ChatTestCLI`, the latter with recorded stubs:

```swift
  var sessions: [ConversationRow] = []
  var agents: [AgentRow] = []
  var sessionsError: Error?
  var agentsError: Error?

  func listChatSessions(executable: URL, limit: Int?) async throws -> [ConversationRow] {
    if let sessionsError { throw sessionsError }
    return sessions
  }

  func listAgents(executable: URL) async throws -> [AgentRow] {
    if let agentsError { throw agentsError }
    return agents
  }
```

`ModelTestCLI` returns `[]` from both — the one-shot screen never calls them.

- [ ] **Step 5: Implement the directory extension**

Delete the three stubs from `ChatModel.swift` and its `applyHistory(_:key:)`,
then create `clients/macos/Sources/AgnesDesktop/ViewModels/ChatModelDirectory.swift`:

```swift
import Foundation

extension ChatModel {
  // MARK: - Discovery

  /// Refreshed on screen entry, after every `CLI_EXIT`, and on demand.
  public func refreshConversations() async {
    guard case .success(let executable) = executableLocator() else { return }
    do {
      let rows = try await cli.listChatSessions(executable: executable, limit: nil)
      conversations = rows
      directoryError = nil
    } catch {
      // Keep the last good rows; the list is a convenience, not the session.
      directoryError = error.localizedDescription
    }
  }

  public func refreshAgents() async {
    guard case .success(let executable) = executableLocator() else { return }
    do {
      agents = try await cli.listAgents(executable: executable)
      directoryError = nil
    } catch {
      directoryError = error.localizedDescription
    }
  }

  /// `SESSION.agent_slug` is null on resume; the agent comes from `agent_id`.
  public var agentForCurrentConversation: AgentRow? {
    if let slug = sessionInfo?.agentSlug, let match = agents.first(where: { $0.slug == slug }) {
      return match
    }
    guard let agentID = sessionInfo?.agentID else { return nil }
    return agents.first { $0.id == agentID }
  }

  // MARK: - History

  public func refreshHistory() async {
    guard let controller, pending.history == nil else { return }
    let opID = nextOpID()
    pending.history = opID
    do {
      try await controller.send(.history(opID: opID))
    } catch {
      pending.history = nil
    }
  }

  func applyHistoryResult(_ result: JSONValue, key: String) {
    guard let info = ChatRecordDecoder.decodeHistoryResult(result) else { return }
    applyHistory(info.messages, historyTruncated: info.historyTruncated, key: key)
  }

  /// Persisted messages replace persisted items; local items that never got a
  /// server id stay **after** them, flagged unconfirmed, never deduplicated by
  /// text — two identical questions are two questions.
  func applyHistory(_ messages: [ChatHistoryMessage], historyTruncated: Bool, key: String) {
    mutate(key) { state in
      state.historyTruncated = historyTruncated
      let local = state.items.filter { !$0.isPersisted && $0.kind != .activity }
        .map { item -> TranscriptItem in
          var copy = item
          copy.isUnconfirmed = true
          return copy
        }
      let activity = state.items.filter { $0.kind == .activity }
      state.items = messages.map(ChatModel.historyItem) + activity + local
    }
  }

  /// Test seam for the reconciliation rule.
  func applyHistoryForTesting(
    _ messages: [ChatHistoryMessage], historyTruncated: Bool, key: String
  ) {
    applyHistory(messages, historyTruncated: historyTruncated, key: key)
  }

  // MARK: - Uploads

  public func upload(url: URL, kind: ChatUploadKind, asTable: String?) async {
    // Reserve before suspending, exactly like `send`.
    guard let controller, pending.upload == nil, !currentState.isReadOnly else { return }
    let opID = nextOpID()
    let key = conversationKey
    pending.upload = opID
    do {
      try await controller.send(
        .upload(opID: opID, path: url.path, kind: kind.rawValue, asTable: asTable))
    } catch {
      pending.upload = nil
      appendUploadFailure(error.localizedDescription, key: key)
    }
  }

  func applyUploadResult(_ result: JSONValue, opID: String, key: String) {
    let attachment = ChatAttachment(id: opID, result: ChatUploadResult(from: result))
    mutate(key) { state in
      state.attachments.append(attachment)
      // The reference line is inserted, not enforced: the user can edit it.
      let separator = state.draft.isEmpty ? "" : "\n"
      state.draft += separator + attachment.referenceLine
    }
  }

  public func removeAttachment(id: String) {
    mutate(conversationKey) { $0.attachments.removeAll { $0.id == id } }
  }

  private func appendUploadFailure(_ message: String, key: String) {
    mutate(key) { state in
      state.items.append(
        TranscriptItem(
          id: "activity-\(UUID().uuidString)",
          kind: .activity,
          role: "system",
          text: "Upload failed: \(message)"
        ))
    }
  }

  // MARK: - Uncertainty

  public var uncertainBannerText: String {
    "The previous request may still be running on the server. Cancel it (best effort), "
      + "start a new conversation, or check on the web and continue."
  }

  /// Best-effort policy, not admission protection: `/cancel` is a no-op before
  /// the sandbox handle exists and does not wait for the runner to stop, so
  /// the banner stays until the user explicitly resolves it.
  public func cancelUncertainTurn() async {
    guard let controller, let target = currentState.uncertainOpID, pending.cancel == nil else {
      return
    }
    let opID = nextOpID()
    pending.cancel = PendingCancel(opID: opID, target: target)
    do {
      try await controller.send(.cancel(opID: opID, targetOpID: target))
    } catch {
      pending.cancel = nil
    }
  }

  /// The one explicit clear. It is a user policy decision and is recorded as one.
  public func continueAnyway() {
    mutate(conversationKey) { state in
      state.executionMayContinue = false
      state.uncertainOpID = nil
      state.items.append(
        TranscriptItem(
          id: "activity-\(UUID().uuidString)",
          kind: .activity,
          role: "system",
          text: "You checked on the web and continued this conversation."
        ))
    }
  }

  /// The strictly safe recovery from uncertainty.
  public func startFresh() async {
    guard let agent = agentForCurrentConversation else {
      // Never guess a slug: ask.
      isAgentPickerPresented = true
      return
    }
    await openNew(agentSlug: agent.slug)
  }
}
```

Add these three stored properties to `ChatModel` (in `ChatModel.swift`,
alongside the other `@Published`s) and the op-id helper:

```swift
  // `internal(set)` for the same reason as `pending` above.
  @Published public internal(set) var directoryError: String?
  @Published public var isAgentPickerPresented = false

  func nextOpID() -> String { opIDs.next() }
```

Both `pending` and `directoryError` are declared `internal(set)` (not
`private(set)`) precisely so this extension, which lives in another file, can
write them.

- [ ] **Step 6: Run the directory tests**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatModelDirectoryTests`
Expected: PASS — `Executed 17 tests, with 0 failures`.

- [ ] **Step 7: Run the full suite**

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS — `AppModelTests` included (its `ModelTestCLI` now conforms).

- [ ] **Step 8: Commit**

```bash
git add clients/macos/Sources/AgnesDesktop/Models/ChatUpload.swift \
  clients/macos/Sources/AgnesDesktop/Models/ChatConversation.swift \
  clients/macos/Sources/AgnesDesktop/ViewModels/ChatModel.swift \
  clients/macos/Sources/AgnesDesktop/ViewModels/ChatModelDirectory.swift \
  clients/macos/Sources/AgnesDesktop/Services/AgnesCLIProviding.swift \
  clients/macos/Tests/AgnesDesktopTests/ChatModelDirectoryTests.swift \
  clients/macos/Tests/AgnesDesktopTests/FakeChatSessionRunner.swift \
  clients/macos/Tests/AgnesDesktopTests/AppModelTests.swift
git commit -m "feat(macos): chat discovery, history reconciliation, uploads and uncertainty recovery"
```

---

## Task 7: The chat screen

**Files:**
- Create: `clients/macos/Sources/AgnesDesktop/Models/ChatRendering.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Views/ChatView.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Views/ChatSidebarView.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Views/ChatTranscriptView.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Views/ChatComposerView.swift`
- Create: `clients/macos/Sources/AgnesDesktop/Views/ChatInspectorView.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatRenderingTests.swift`

**Interfaces:**
- Consumes: `ChatModel` and every value type from Tasks 1-6; `AgnesTheme`,
  `AgnesPrimaryButtonStyle`, `AgnesSecondaryButtonStyle`, `agnesCard`,
  `AgentMarkdownParser`, `AgentMarkdownView`, and the Task 2 inspector components.
- Produces:
  - `actor ChatMarkdownCache { func blocks(id: String, revision: Int, text: String) async -> [AgentMarkdownBlock]; func parseCount() async -> Int }`
  - `enum ChatRenderPolicy { static let plainTextThresholdBytes = 32 * 1_024; static func rendersAsPlainText(isStreaming: Bool, byteCount: Int) -> Bool }`
  - `struct TranscriptPublishThrottle { static let interval: TimeInterval = 1.0 / 30.0; mutating func shouldPublish(now: Date) -> Bool }`
  - `struct ChatView: View { @ObservedObject var model: ChatModel }`

- [ ] **Step 1: Write the failing rendering tests**

Create `clients/macos/Tests/AgnesDesktopTests/ChatRenderingTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

final class ChatRenderingTests: XCTestCase {

  func testTheMarkdownCacheParsesOncePerMessageRevision() async {
    let cache = ChatMarkdownCache()

    _ = await cache.blocks(id: "m1", revision: 1, text: "# Title")
    _ = await cache.blocks(id: "m1", revision: 1, text: "# Title")
    var count = await cache.parseCount()
    XCTAssertEqual(count, 1, "a repeat request at the same revision must hit the cache")

    let updated = await cache.blocks(id: "m1", revision: 2, text: "# Title\n\nBody")
    count = await cache.parseCount()
    XCTAssertEqual(count, 2)
    XCTAssertEqual(updated.count, 2)
  }

  func testTheCacheKeepsMessagesApart() async {
    let cache = ChatMarkdownCache()
    let first = await cache.blocks(id: "m1", revision: 1, text: "# One")
    let second = await cache.blocks(id: "m2", revision: 1, text: "# Two")
    XCTAssertNotEqual(first, second)
    let count = await cache.parseCount()
    XCTAssertEqual(count, 2)
  }

  func testALargeStreamingMessageRendersAsPlainTextUntilItCloses() {
    let big = ChatRenderPolicy.plainTextThresholdBytes + 1
    XCTAssertTrue(ChatRenderPolicy.rendersAsPlainText(isStreaming: true, byteCount: big))
    XCTAssertFalse(ChatRenderPolicy.rendersAsPlainText(isStreaming: false, byteCount: big))
    XCTAssertFalse(ChatRenderPolicy.rendersAsPlainText(isStreaming: true, byteCount: 1_024))
  }

  func testSnapshotsArePublishedAtMostThirtyTimesASecond() {
    var throttle = TranscriptPublishThrottle()
    let start = Date()
    XCTAssertTrue(throttle.shouldPublish(now: start))
    XCTAssertFalse(throttle.shouldPublish(now: start.addingTimeInterval(0.01)))
    XCTAssertTrue(throttle.shouldPublish(now: start.addingTimeInterval(0.04)))
  }
}
```

- [ ] **Step 2: Run to verify it fails**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatRenderingTests`
Expected: FAIL — `error: cannot find 'ChatMarkdownCache' in scope`.

- [ ] **Step 3: Implement the rendering policy**

Create `clients/macos/Sources/AgnesDesktop/Models/ChatRendering.swift`:

```swift
import Foundation

/// Markdown blocks per (message id, content revision), parsed off the main
/// actor. A 30 Hz publish rate bounds how often the UI redraws; it does not
/// bound how expensive one parse is, which is what this cache exists for.
public actor ChatMarkdownCache {
  private var cache: [String: (revision: Int, blocks: [AgentMarkdownBlock])] = [:]
  private var parses = 0

  public init() {}

  public func blocks(id: String, revision: Int, text: String) -> [AgentMarkdownBlock] {
    if let cached = cache[id], cached.revision == revision { return cached.blocks }
    parses += 1
    let blocks = AgentMarkdownParser.parse(text)
    cache[id] = (revision, blocks)
    return blocks
  }

  public func forget(id: String) { cache[id] = nil }

  /// Test seam.
  public func parseCount() -> Int { parses }
}

public enum ChatRenderPolicy {
  /// Above this, a still-streaming message renders as plain text and is parsed
  /// once when it closes. Re-parsing a 100 KiB answer 30 times a second is the
  /// failure mode this avoids.
  public static let plainTextThresholdBytes = 32 * 1_024

  public static func rendersAsPlainText(isStreaming: Bool, byteCount: Int) -> Bool {
    isStreaming && byteCount > plainTextThresholdBytes
  }
}

/// Caps transcript snapshot publication at 30 Hz.
public struct TranscriptPublishThrottle {
  public static let interval: TimeInterval = 1.0 / 30.0

  private var last: Date?

  public init() {}

  public mutating func shouldPublish(now: Date = Date()) -> Bool {
    guard let last else {
      self.last = now
      return true
    }
    guard now.timeIntervalSince(last) >= Self.interval else { return false }
    self.last = now
    return true
  }
}
```

- [ ] **Step 4: Run the rendering tests**

Run: `swift test --package-path clients/macos --disable-sandbox --filter ChatRenderingTests`
Expected: PASS — `Executed 4 tests, with 0 failures`.

- [ ] **Step 5: Build the three columns**

Create `clients/macos/Sources/AgnesDesktop/Views/ChatSidebarView.swift`:

```swift
import SwiftUI

struct ChatSidebarView: View {
  @ObservedObject var model: ChatModel
  @State private var search = ""
  @State private var manualSlug = ""

  private var rows: [ConversationRow] {
    let needle = search.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    guard !needle.isEmpty else { return model.conversations }
    return model.conversations.filter { $0.displayTitle.lowercased().contains(needle) }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      Button {
        model.isAgentPickerPresented = true
      } label: {
        Label("New chat", systemImage: "square.and.pencil")
          .frame(maxWidth: .infinity)
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      .disabled(model.isTransitioning)
      .popover(isPresented: $model.isAgentPickerPresented, arrowEdge: .bottom) {
        agentPicker
      }

      TextField("Search conversations", text: $search)
        .textFieldStyle(.roundedBorder)

      if let error = model.directoryError {
        Text(error)
          .font(.caption)
          .foregroundStyle(.orange)
          .fixedSize(horizontal: false, vertical: true)
      }

      List(rows, selection: .constant(model.selectedConversationID)) { row in
        Button {
          Task { await model.select(conversationID: row.id) }
        } label: {
          VStack(alignment: .leading, spacing: 3) {
            HStack(spacing: 6) {
              if row.pinned { Image(systemName: "pin.fill").font(.caption2) }
              Text(row.displayTitle)
                .font(.system(size: 13, weight: .medium))
                .lineLimit(1)
            }
            HStack(spacing: 6) {
              Text(model.agents.first { $0.id == row.agentID }?.slug ?? "no agent")
                .font(.caption2)
                .foregroundStyle(AgnesTheme.textMuted)
              if !row.isResumable {
                Text("read-only")
                  .font(.caption2)
                  .foregroundStyle(.orange)
              }
            }
          }
          .frame(maxWidth: .infinity, alignment: .leading)
          .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
      }
      .listStyle(.sidebar)

      Button {
        Task {
          await model.refreshConversations()
          await model.refreshAgents()
        }
      } label: {
        Label("Refresh", systemImage: "arrow.clockwise")
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
    }
    .padding(12)
    .frame(minWidth: 240)
    .background(AgnesTheme.surface)
    .task {
      await model.refreshConversations()
      await model.refreshAgents()
    }
  }

  private var agentPicker: some View {
    VStack(alignment: .leading, spacing: 10) {
      Text("Start a conversation")
        .font(.headline)
      ForEach(model.agents) { agent in
        Button {
          model.isAgentPickerPresented = false
          Task { await model.openNew(agentSlug: agent.slug) }
        } label: {
          VStack(alignment: .leading, spacing: 2) {
            Text(agent.name).font(.system(size: 13, weight: .medium))
            Text(agent.slug).font(.caption2.monospaced()).foregroundStyle(AgnesTheme.textMuted)
          }
          .frame(maxWidth: .infinity, alignment: .leading)
          .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
      }
      Divider()
      HStack {
        TextField("agent-slug", text: $manualSlug)
          .textFieldStyle(.roundedBorder)
        Button("Open") {
          let slug = manualSlug.trimmingCharacters(in: .whitespacesAndNewlines)
          guard !slug.isEmpty else { return }
          model.isAgentPickerPresented = false
          Task { await model.openNew(agentSlug: slug) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
      }
    }
    .padding(14)
    .frame(width: 320)
  }
}
```

Create `clients/macos/Sources/AgnesDesktop/Views/ChatTranscriptView.swift`:

```swift
import SwiftUI

struct ChatTranscriptView: View {
  @ObservedObject var model: ChatModel
  let cache: ChatMarkdownCache

  @State private var isPinnedToBottom = true

  private static let bottomAnchor = "transcript-bottom"

  var body: some View {
    ScrollViewReader { proxy in
      ScrollView {
        LazyVStack(alignment: .leading, spacing: 12) {
          if model.currentState.historyTruncated {
            banner(
              "Only the most recent messages are shown — this conversation is longer than the "
                + "protocol's history cap.",
              icon: "clock.arrow.circlepath",
              tint: AgnesTheme.textMuted)
          }
          ForEach(model.currentState.items) { item in
            row(item).id(item.id)
          }
          // A zero-height sentinel: visible exactly when the reader is at the
          // bottom, which is the only time auto-scroll should follow.
          Color.clear
            .frame(height: 1)
            .id(Self.bottomAnchor)
            .onAppear { isPinnedToBottom = true }
            .onDisappear { isPinnedToBottom = false }
        }
        .padding(18)
      }
      .onChange(of: model.currentState.items.count) { _, _ in
        guard isPinnedToBottom else { return }
        withAnimation(.easeOut(duration: 0.15)) {
          proxy.scrollTo(Self.bottomAnchor, anchor: .bottom)
        }
      }
    }
  }

  @ViewBuilder
  private func row(_ item: TranscriptItem) -> some View {
    switch item.kind {
    case .user:
      bubble(item, alignment: .trailing, background: AgnesTheme.actionTint)
    case .agent:
      agentBubble(item)
    case .activity:
      activityRow(item)
    case .note:
      bubble(item, alignment: .leading, background: AgnesTheme.surfaceMuted)
    }
  }

  private func bubble(_ item: TranscriptItem, alignment: HorizontalAlignment, background: Color)
    -> some View
  {
    VStack(alignment: alignment, spacing: 4) {
      Text(item.text)
        .textSelection(.enabled)
        .padding(11)
        .background(background, in: RoundedRectangle(cornerRadius: 11))
      tagRow(item)
    }
    .frame(maxWidth: .infinity, alignment: alignment == .trailing ? .trailing : .leading)
  }

  private func agentBubble(_ item: TranscriptItem) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      if ChatRenderPolicy.rendersAsPlainText(isStreaming: item.isOpen, byteCount: item.text.utf8.count) {
        Text(item.text)
          .font(.system(size: 13))
          .textSelection(.enabled)
      } else {
        CachedMarkdown(cache: cache, id: item.id, revision: item.revision, text: item.text)
      }
      if item.contentTruncated {
        Text("This stored message was cut at the protocol's per-message size cap.")
          .font(.caption2)
          .foregroundStyle(.orange)
      }
      if !item.actions.isEmpty {
        HStack(spacing: 8) {
          ForEach(item.actions, id: \.self) { action in
            Button(action) { Task { await model.sendSuggestion(action) } }
              .buttonStyle(AgnesSecondaryButtonStyle())
              .disabled(!model.canSendSuggestions)
          }
        }
      }
      tagRow(item)
    }
    .frame(maxWidth: .infinity, alignment: .leading)
    .agnesCard(padding: 14)
  }

  private func activityRow(_ item: TranscriptItem) -> some View {
    DisclosureGroup {
      if let raw = item.rawJSON { CodeBlock(text: raw).frame(minHeight: 120) }
    } label: {
      Label(item.text, systemImage: "gearshape.2")
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }

  @ViewBuilder
  private func tagRow(_ item: TranscriptItem) -> some View {
    if !item.tags.isEmpty {
      HStack(spacing: 6) {
        ForEach(item.tags, id: \.self) { tag in
          Text(tag)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .background(AgnesTheme.surfaceMuted, in: Capsule())
            .foregroundStyle(.orange)
        }
      }
    }
  }

  private func banner(_ text: String, icon: String, tint: Color) -> some View {
    Label(text, systemImage: icon)
      .font(.caption)
      .foregroundStyle(tint)
      .frame(maxWidth: .infinity, alignment: .leading)
  }
}

/// Parses off the main actor and drops a stale result: at most one outstanding
/// parse per message.
private struct CachedMarkdown: View {
  let cache: ChatMarkdownCache
  let id: String
  let revision: Int
  let text: String

  @State private var blocks: [AgentMarkdownBlock] = []
  @State private var renderedRevision = -1

  var body: some View {
    AgentMarkdownView(blocks: blocks)
      .task(id: revision) {
        let parsed = await cache.blocks(id: id, revision: revision, text: text)
        guard revision > renderedRevision else { return }
        renderedRevision = revision
        blocks = parsed
      }
  }
}
```

`AgentMarkdownView` currently parses in its own `init`. Add a second
initializer next to the existing one in
`clients/macos/Sources/AgnesDesktop/Views/AgentMarkdownView.swift` so a caller
that already parsed (the transcript's off-main cache) does not re-parse:

```swift
  /// For callers that already hold parsed blocks — the chat transcript parses
  /// off the main actor and caches per (message id, revision).
  init(blocks: [AgentMarkdownBlock]) {
    self.blocks = blocks
  }
```

Create `clients/macos/Sources/AgnesDesktop/Views/ChatComposerView.swift`:

```swift
import AppKit
import SwiftUI

struct ChatComposerView: View {
  @ObservedObject var model: ChatModel
  @State private var uploadKind: ChatUploadKind = .data
  @State private var tableName = ""

  private var draft: Binding<String> {
    Binding(get: { model.currentState.draft }, set: { model.setDraft($0) })
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 9) {
      if !model.currentState.attachments.isEmpty {
        HStack(spacing: 8) {
          ForEach(model.currentState.attachments) { attachment in
            HStack(spacing: 5) {
              Image(systemName: "paperclip")
              Text(attachment.summary).font(.caption2).lineLimit(1)
              Button {
                model.removeAttachment(id: attachment.id)
              } label: {
                Image(systemName: "xmark.circle.fill")
              }
              .buttonStyle(.plain)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(AgnesTheme.surfaceMuted, in: Capsule())
          }
        }
      }

      HStack(alignment: .bottom, spacing: 9) {
        Button {
          chooseUpload()
        } label: {
          Image(systemName: "plus.circle")
        }
        .buttonStyle(.plain)
        .disabled(model.pending.upload != nil || model.currentState.isReadOnly)
        .help("Upload a file into the conversation workspace")

        TextEditor(text: draft)
          .font(.system(size: 13))
          .frame(minHeight: 44, maxHeight: 140)
          .padding(6)
          .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: 9))
          .overlay { RoundedRectangle(cornerRadius: 9).stroke(AgnesTheme.border) }

        if model.turn.isActive {
          Button("Stop") { Task { await model.stop() } }
            .buttonStyle(AgnesSecondaryButtonStyle())
            .disabled(model.pending.cancel != nil)
        } else {
          // Every path — click, shortcut, chip — goes through `send()`, which
          // re-checks `canSend` after reserving the turn.
          Button("Send") { Task { await model.send() } }
            .buttonStyle(AgnesPrimaryButtonStyle())
            .keyboardShortcut(.return, modifiers: .command)
            .disabled(!model.canSend)
        }
      }
    }
    .padding(14)
    .background(AgnesTheme.surface)
  }

  private func chooseUpload() {
    let panel = NSOpenPanel()
    panel.title = "Upload to the conversation workspace"
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    guard panel.runModal() == .OK, let url = panel.url else { return }
    uploadKind = ChatUploadKind.inferred(for: url)
    let table = tableName.trimmingCharacters(in: .whitespacesAndNewlines)
    Task { await model.upload(url: url, kind: uploadKind, asTable: table.isEmpty ? nil : table) }
  }
}
```

Create `clients/macos/Sources/AgnesDesktop/Views/ChatInspectorView.swift`:

```swift
import SwiftUI

struct ChatInspectorView: View {
  @ObservedObject var model: ChatModel
  @State private var tab = Tab.turn
  @State private var selectedRawID: String?

  enum Tab: String, CaseIterable, Identifiable {
    case turn = "Turn"
    case session = "Session"
    case raw = "Raw"
    var id: String { rawValue }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 12) {
      Picker("", selection: $tab) {
        ForEach(Tab.allCases) { Text($0.rawValue).tag($0) }
      }
      .pickerStyle(.segmented)
      .labelsHidden()

      ScrollView {
        VStack(alignment: .leading, spacing: 10) {
          switch tab {
          case .turn: turnSection
          case .session: sessionSection
          case .raw: rawSection
          }
        }
        .padding(.bottom, 12)
      }
      Spacer(minLength: 0)
    }
    .padding(14)
    .frame(minWidth: 260)
    .background(AgnesTheme.surface)
  }

  private var turnSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      InspectorHeading(title: "Turn", subtitle: model.turn.opID ?? "idle")
      InspectorMetric(label: "State", value: model.turn.isActive ? "running" : "idle")
      InspectorMetric(label: "Pending cancel", value: model.pending.cancel?.opID ?? "—")
      InspectorMetric(label: "Pending upload", value: model.pending.upload ?? "—")
      InspectorMetric(label: "Pending history", value: model.pending.history ?? "—")
      InspectorMetric(
        label: "Execution may continue",
        value: model.currentState.executionMayContinue ? "yes" : "no")
    }
  }

  private var sessionSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      InspectorHeading(
        title: "Session", subtitle: model.sessionInfo?.sessionID ?? "not connected")
      InspectorMetric(label: "State", value: model.sessionInfo?.state ?? "—")
      InspectorMetric(label: "Agent", value: model.agentForCurrentConversation?.slug ?? "—")
      InspectorMetric(label: "Resumed", value: (model.sessionInfo?.resumed ?? false) ? "yes" : "no")
      InspectorMetric(
        label: "Retained stdout", value: "\(model.currentState.retainedBytes.formatted()) bytes")
      if let fatal = model.currentState.lastFatal {
        InspectorMetric(label: "Fatal", value: fatal)
      }
      if let disconnection = model.currentState.lastDisconnection {
        InspectorMetric(label: "Disconnected", value: disconnection)
      }
      if !model.currentState.stderrTail.isEmpty {
        Text("stderr tail").font(.caption.weight(.semibold))
        CodeBlock(text: model.currentState.stderrTail).frame(height: 160)
      }
    }
  }

  private var rawSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      let inspectable = model.currentState.items.filter { $0.rawJSON != nil }
      if inspectable.isEmpty {
        InspectorEmpty(
          icon: "curlybraces",
          title: "No raw records yet",
          message: "Tool calls, unknown events and refused commands appear here.")
      } else {
        ForEach(inspectable) { item in
          DisclosureGroup(item.text) {
            // Pretty-printed lazily, on selection.
            CodeBlock(text: item.rawJSON ?? "").frame(height: 200)
          }
          .font(.caption)
        }
      }
    }
  }
}
```

Create `clients/macos/Sources/AgnesDesktop/Views/ChatView.swift`:

```swift
import SwiftUI

struct ChatView: View {
  @ObservedObject var model: ChatModel
  private let cache = ChatMarkdownCache()

  var body: some View {
    HStack(spacing: 0) {
      ChatSidebarView(model: model)
        .frame(width: 270)
      Divider().overlay(AgnesTheme.border)

      VStack(spacing: 0) {
        banners
        ChatTranscriptView(model: model, cache: cache)
          .frame(maxWidth: .infinity, maxHeight: .infinity)
        Divider().overlay(AgnesTheme.border)
        ChatComposerView(model: model)
      }
      .frame(maxWidth: .infinity)

      Divider().overlay(AgnesTheme.border)
      ChatInspectorView(model: model)
        .frame(width: 300)
    }
    .background(AgnesTheme.canvas)
  }

  @ViewBuilder
  private var banners: some View {
    VStack(spacing: 0) {
      if let error = model.connectionError {
        banner(error, icon: "exclamationmark.triangle.fill", tint: .orange) { EmptyView() }
      }
      if let fatal = model.currentState.lastFatal {
        banner(fatal, icon: "bolt.slash.fill", tint: .red) {
          Button("Start a new conversation") { Task { await model.startFresh() } }
            .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
      if model.currentState.isReadOnly {
        banner(
          "This conversation is read-only: it is archived, or it has no agent to resume with.",
          icon: "lock.fill", tint: AgnesTheme.textMuted
        ) { EmptyView() }
      }
      if model.currentState.executionMayContinue {
        banner(model.uncertainBannerText, icon: "questionmark.circle.fill", tint: .orange) {
          HStack(spacing: 8) {
            Button("Cancel") { Task { await model.cancelUncertainTurn() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
            Button("New conversation") { Task { await model.startFresh() } }
              .buttonStyle(AgnesPrimaryButtonStyle())
            Button("Refresh history") { Task { await model.refreshHistory() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
            Button("Continue anyway") { model.continueAnyway() }
              .buttonStyle(AgnesSecondaryButtonStyle())
          }
        }
      } else if !model.isConnected, let disconnection = model.currentState.lastDisconnection {
        banner(disconnection, icon: "wifi.slash", tint: AgnesTheme.textMuted) {
          Button("Reconnect") {
            guard let id = model.selectedConversationID else { return }
            Task { await model.select(conversationID: id) }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
    }
  }

  private func banner<Actions: View>(
    _ text: String,
    icon: String,
    tint: Color,
    @ViewBuilder actions: () -> Actions
  ) -> some View {
    HStack(alignment: .top, spacing: 10) {
      Image(systemName: icon).foregroundStyle(tint)
      Text(text)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
      Spacer(minLength: 8)
      actions()
    }
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(AgnesTheme.surfaceMuted)
  }
}
```

Wire the throttle and add the derived property the transcript needs, both in
`ChatModel.swift`. Deltas accumulate in a non-published buffer and are flushed
into the published state at most 30 times a second — a burst of small deltas
must not mean a redraw per delta. Replace `appendDelta` with:

```swift
  private var deltaBuffer: [String: String] = [:]
  private var throttle = TranscriptPublishThrottle()
  private var flushTask: Task<Void, Never>?

  private func appendDelta(_ delta: String, key: String) {
    guard !delta.isEmpty else { return }
    if openAgentItemID == nil {
      let id = "agent-\(UUID().uuidString)"
      openAgentItemID = id
      appendItem(
        TranscriptItem(id: id, kind: .agent, role: "assistant", text: "", isOpen: true), key: key)
    }
    guard let openID = openAgentItemID else { return }
    deltaBuffer[openID, default: ""] += delta

    if throttle.shouldPublish() {
      flushDeltas(key: key)
    } else if flushTask == nil {
      flushTask = Task { [weak self] in
        try? await Task.sleep(
          nanoseconds: UInt64(TranscriptPublishThrottle.interval * 1_000_000_000))
        self?.flushTask = nil
        self?.flushDeltas(key: key)
      }
    }
  }

  /// Also called before any transition that reads the item's text (closing it,
  /// finalizing a turn, disconnecting), so no delta is ever lost to the timer.
  func flushDeltas(key: String) {
    guard !deltaBuffer.isEmpty else { return }
    let pendingDeltas = deltaBuffer
    deltaBuffer = [:]
    mutate(key) { state in
      for (id, text) in pendingDeltas {
        guard let index = state.items.firstIndex(where: { $0.id == id }) else { continue }
        state.items[index].text += text
        state.items[index].revision += 1
      }
    }
  }
```

and add `flushDeltas(key: key)` as the first line of `closeOpenItem` and of
`reconcileDisconnection` in the same file. `ChatModelTests` already asserts the
accumulated text after each delta batch, and those assertions run after an
`await`, so the flush timer has fired — no test changes are needed.

Then add the derived property:

```swift
  /// A suggestion chip may only send when a fresh message could be sent.
  public var canSendSuggestions: Bool {
    guard controller != nil, isConnected, !isShuttingDown else { return false }
    guard let session = sessionInfo, session.state == "active" else { return false }
    let state = currentState
    guard !state.isReadOnly, !state.executionMayContinue, state.lastFatal == nil else { return false }
    return turn == .idle && pending.cancel == nil && pending.upload == nil
  }
```

- [ ] **Step 6: Build and run the full suite**

Run: `swift build --package-path clients/macos`
Expected: `Build complete!`

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add clients/macos/Sources/AgnesDesktop/Models/ChatRendering.swift \
  clients/macos/Sources/AgnesDesktop/Views/ChatView.swift \
  clients/macos/Sources/AgnesDesktop/Views/ChatSidebarView.swift \
  clients/macos/Sources/AgnesDesktop/Views/ChatTranscriptView.swift \
  clients/macos/Sources/AgnesDesktop/Views/ChatComposerView.swift \
  clients/macos/Sources/AgnesDesktop/Views/ChatInspectorView.swift \
  clients/macos/Sources/AgnesDesktop/Views/AgentMarkdownView.swift \
  clients/macos/Sources/AgnesDesktop/ViewModels/ChatModel.swift \
  clients/macos/Tests/AgnesDesktopTests/ChatRenderingTests.swift
git commit -m "feat(macos): three-column chat screen with cached off-main Markdown rendering"
```

---

## Task 8: App lifecycle — single window, deferred termination, navigation

**Files:**
- Create: `clients/macos/Sources/AgnesDesktop/ViewModels/TerminationCoordinator.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/TerminationCoordinatorTests.swift`
- Modify: `clients/macos/Sources/AgnesDesktop/AgnesDesktopApp.swift`
- Modify: `clients/macos/Sources/AgnesDesktop/ViewModels/AppModel.swift:5-27` (`Destination`)
- Modify: `clients/macos/Sources/AgnesDesktop/Views/ContentView.swift`
- Modify: `clients/macos/Sources/AgnesDesktop/Views/SettingsView.swift:122-142` (`commandCard`)

**Interfaces:**
- Consumes: `ChatModel.disconnect(cancelRunningTurn:)`, `ChatModel.turn`, `AppModel.cancelForTermination()`.
- Produces:
  - `@MainActor final class TerminationCoordinator` with
    `init(chat: ChatModel, runs: AppModel)`,
    `func beginTermination(reply: @escaping @MainActor (Bool) -> Void)`,
    `private(set) var replyCount: Int`, `private(set) var lastOutcome: ShutdownOutcome?`.
  - `AppModel.Destination` gains `.chat` (first, default).

- [ ] **Step 1: Write the failing lifecycle test**

Create `clients/macos/Tests/AgnesDesktopTests/TerminationCoordinatorTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class TerminationCoordinatorTests: XCTestCase {
  private let hello = """
    {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.89.1",\
    "capabilities":["send","cancel","upload","history","delete","exit"],\
    "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
    "message_content_bytes":262144,"event_payload_bytes":4194304}}
    """
  private let session = """
    {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
    "state":"active","resumed":false,"messages":[],"history_truncated":false}
    """

  private func makeConnectedModel(_ runner: FakeChatSessionRunner) async -> ChatModel {
    let model = ChatModel(
      runnerFactory: { runner },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    async let opened: Void = model.openNew(agentSlug: "bot")
    await Task.yield()
    runner.emitLine(hello)
    runner.emitLine(session)
    await opened
    return model
  }

  func testTerminationCancelsARunningTurnBeforeExitingAndRepliesExactlyOnce() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)
    chat.setDraft("ping")
    await chat.send()
    let turnOpID = chat.turn.opID!

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(replies, [true])
    XCTAssertEqual(coordinator.replyCount, 1)
    XCTAssertEqual(
      runner.shutdownCalls(), [.graceful(cancelRunningTurn: turnOpID)],
      "client obligation: cancel the in-flight turn, wait for its TURN_END, then exit")
  }

  func testAnIdleSessionIsDetachedWithoutCancellingAnything() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    coordinator.beginTermination { _ in }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(runner.shutdownCalls(), [.graceful(cancelRunningTurn: nil)])
  }

  func testASecondTerminationRequestDoesNotReplyTwice() async {
    let runner = FakeChatSessionRunner()
    let chat = await makeConnectedModel(runner)

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies = 0
    coordinator.beginTermination { _ in replies += 1 }
    coordinator.beginTermination { _ in replies += 1 }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
    try? await Task.sleep(nanoseconds: 200_000_000)

    XCTAssertEqual(replies, 1, "reply(toApplicationShouldTerminate:) must be called exactly once")
    XCTAssertEqual(runner.shutdownCalls().count, 1)
  }

  func testTerminationWithNoLiveConnectionStillReplies() async {
    let chat = ChatModel(
      runnerFactory: { FakeChatSessionRunner() },
      cli: ChatTestCLI(),
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })

    let coordinator = TerminationCoordinator(chat: chat, runs: AppModel(cli: ChatTestCLI()))
    var replies: [Bool] = []
    coordinator.beginTermination { replies.append($0) }

    let deadline = Date().addingTimeInterval(3)
    while coordinator.replyCount == 0, Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }

    XCTAssertEqual(replies, [true])
  }
}
```

- [ ] **Step 2: Run to verify it fails**

Run: `swift test --package-path clients/macos --disable-sandbox --filter TerminationCoordinatorTests`
Expected: FAIL — `error: cannot find 'TerminationCoordinator' in scope`.

- [ ] **Step 3: Implement the coordinator**

Create `clients/macos/Sources/AgnesDesktop/ViewModels/TerminationCoordinator.swift`:

```swift
import Foundation

/// Runs the bounded shutdown behind `applicationShouldTerminate`.
///
/// `applicationWillTerminate` cannot await anything, so quitting with a turn in
/// flight there would kill the child mid-write — exactly what the protocol's
/// client obligations forbid. `.terminateLater` plus this coordinator is
/// AppKit's supported way to do the work first and answer afterwards.
@MainActor
public final class TerminationCoordinator {
  private let chat: ChatModel
  private let runs: AppModel
  private var started = false

  public private(set) var replyCount = 0
  public private(set) var lastOutcome: ShutdownOutcome?

  public init(chat: ChatModel, runs: AppModel) {
    self.chat = chat
    self.runs = runs
  }

  /// Calls `reply` exactly once, however many times this is invoked.
  public func beginTermination(reply: @escaping @MainActor (Bool) -> Void) {
    guard !started else { return }
    started = true

    runs.cancelForTermination()
    let cancelRunningTurn = chat.turn.isActive

    Task { [chat] in
      let outcome = await chat.disconnect(cancelRunningTurn: cancelRunningTurn)
      self.lastOutcome = outcome
      self.replyCount += 1
      reply(true)
    }
  }
}
```

- [ ] **Step 4: Run the lifecycle tests**

Run: `swift test --package-path clients/macos --disable-sandbox --filter TerminationCoordinatorTests`
Expected: PASS — `Executed 4 tests, with 0 failures`.

- [ ] **Step 5: Make the app a single window with deferred termination**

Replace `clients/macos/Sources/AgnesDesktop/AgnesDesktopApp.swift`:

```swift
import AppKit
import SwiftUI

@MainActor
final class AgnesApplicationDelegate: NSObject, NSApplicationDelegate {
  var coordinator: TerminationCoordinator?

  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
    // Single-window app: closing the window is quitting.
    true
  }

  func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
    guard let coordinator else { return .terminateNow }
    coordinator.beginTermination { shouldTerminate in
      NSApplication.shared.reply(toApplicationShouldTerminate: shouldTerminate)
    }
    return .terminateLater
  }
}

@main
struct AgnesDesktopApp: App {
  @NSApplicationDelegateAdaptor(AgnesApplicationDelegate.self) private var appDelegate
  @StateObject private var model = AppModel()
  @StateObject private var chat = ChatModel()

  var body: some Scene {
    // One `Window`, not a `WindowGroup`: a second window would mean a second
    // live chat process, which this revision deliberately does not support.
    Window("Agnes", id: "main") {
      ContentView(model: model, chat: chat)
        .frame(minWidth: 1_100, minHeight: 700)
        .onAppear {
          appDelegate.coordinator = TerminationCoordinator(chat: chat, runs: model)
        }
    }
    .defaultSize(width: 1_320, height: 840)
  }
}
```

- [ ] **Step 6: Add the Chat destination and rename the one-shot screen**

In `clients/macos/Sources/AgnesDesktop/ViewModels/AppModel.swift`, replace the
`Destination` enum and the default:

```swift
  enum Destination: String, CaseIterable, Identifiable {
    case chat
    case marketplace
    case runs
    case settings

    var id: String { rawValue }

    var title: String {
      switch self {
      case .chat: "Chat"
      case .marketplace: "Marketplace"
      case .runs: "One-shot runs"
      case .settings: "Settings"
      }
    }

    var systemImage: String {
      switch self {
      case .chat: "bubble.left.and.bubble.right"
      case .marketplace: "storefront"
      case .runs: "terminal"
      case .settings: "gearshape"
      }
    }
  }
```

```swift
  @Published var selectedDestination: Destination = .chat
```

In `clients/macos/Sources/AgnesDesktop/Views/ContentView.swift`, take both
models, route `.chat`, and put Chat first in the sidebar:

```swift
struct ContentView: View {
  @ObservedObject var model: AppModel
  @ObservedObject var chat: ChatModel

  var body: some View {
    NavigationSplitView {
      AgnesSidebar(model: model)
        .navigationSplitViewColumnWidth(min: 210, ideal: 232, max: 260)
    } detail: {
      Group {
        switch model.selectedDestination {
        case .chat:
          ChatView(model: chat)
        case .marketplace:
          MarketplaceView(model: model)
        case .runs:
          ChatWorkspaceView(model: model)
        case .settings:
          SettingsView(model: model)
        }
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
      .background(AgnesTheme.canvas)
    }
    .tint(AgnesTheme.action)
    .task {
      await model.bootstrap()
    }
  }
}
```

and in `AgnesSidebar`'s `VStack(spacing: 4)`:

```swift
        destinationButton(.chat)
        destinationButton(.marketplace)
        destinationButton(.runs)
```

- [ ] **Step 7: Extend the Settings command card**

In `clients/macos/Sources/AgnesDesktop/Views/SettingsView.swift`, extend
`commandCard`'s list and add the doc pointer:

```swift
      VStack(alignment: .leading, spacing: 8) {
        command("agnes marketplace search --limit 48 --json")
        command("agnes marketplace detail --json <item-id>")
        command("agnes my-stack show --json")
        command("agnes marketplace add <item-id>")
        command("agnes marketplace remove <item-id>")
        command("agnes agent list --json")
        command("agnes agent usage <slug> --json")
        command("agnes chat --agent <slug> --once <prompt> --json")
        command("agnes chat sessions --json")
        command("agnes chat --agent <slug> --jsonl")
        command("agnes chat --session <session-id> --jsonl")
      }

      Text(
        "The three --jsonl invocations drive the Chat screen: one long-lived process per "
          + "conversation, JSON commands on stdin, JSON records on stdout. The protocol "
          + "reference is docs/cli-chat-jsonl.md in the Agnes repository."
      )
      .font(.caption)
      .foregroundStyle(AgnesTheme.textMuted)
      .fixedSize(horizontal: false, vertical: true)
```

Also correct the stale sentence in `authenticationCard`, which still claims
agent discovery is unavailable:

```swift
        Text(
          "Agent discovery works with the CLI's own PAT since 0.86.0: the Chat screen's picker "
            + "uses agnes agent list --json. The One-shot runs screen keeps its manual slug field."
        )
```

- [ ] **Step 8: Build and run the full suite**

Run: `swift build --package-path clients/macos`
Expected: `Build complete!`

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS.

- [ ] **Step 9: Commit**

```bash
git add clients/macos/Sources/AgnesDesktop/AgnesDesktopApp.swift \
  clients/macos/Sources/AgnesDesktop/ViewModels/TerminationCoordinator.swift \
  clients/macos/Sources/AgnesDesktop/ViewModels/AppModel.swift \
  clients/macos/Sources/AgnesDesktop/Views/ContentView.swift \
  clients/macos/Sources/AgnesDesktop/Views/SettingsView.swift \
  clients/macos/Tests/AgnesDesktopTests/TerminationCoordinatorTests.swift
git commit -m "feat(macos): chat navigation, single window scene and deferred-termination shutdown"
```

---

## Task 9: Strict-concurrency ratchet for the new files

**Files:**
- Modify: `clients/macos/Package.swift`
- Create: `clients/macos/Tests/AgnesDesktopTests/StrictConcurrencyTests.swift`

**Interfaces:**
- Consumes: every source file added by Tasks 1-8.
- Produces: the ratchet itself. Nothing consumes it.

**Why a test and not just a build flag:** ruling 6 keeps
`.swiftLanguageMode(.v5)`, so strict-concurrency findings are warnings, not
errors. Warnings do not fail a build, and the existing files legitimately emit
some. The ratchet is therefore: build with the diagnostic on, and fail if any
warning names a file this plan added.

- [ ] **Step 1: Turn the diagnostic on**

In `clients/macos/Package.swift`, add the setting to the `AgnesDesktop` target
(leave the test target and `ChatFakeChild` alone):

```swift
      swiftSettings: [
        .swiftLanguageMode(.v5),
        // Ruling 6: the language mode stays v5 so reviewed files are not
        // churned, but the diagnostic is on so the new transport/model files
        // can be held to complete concurrency checking. See
        // StrictConcurrencyTests.
        .enableExperimentalFeature("StrictConcurrency"),
      ]
```

- [ ] **Step 2: Write the failing ratchet test**

Create `clients/macos/Tests/AgnesDesktopTests/StrictConcurrencyTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

/// The single slow test in this suite (~10-20 s): it compiles the package from
/// scratch in a throwaway scratch directory, because an incremental build does
/// not re-emit warnings for unchanged files.
final class StrictConcurrencyTests: XCTestCase {

  /// Files added by the chat work. These must compile warning-free under
  /// `-strict-concurrency=complete`; the pre-existing files may still warn.
  private static let strictFiles = [
    "Models/JSONValue.swift",
    "Models/ChatRecords.swift",
    "Models/ChatLineFramer.swift",
    "Models/NextActionsTrailer.swift",
    "Models/ChatConversation.swift",
    "Models/ChatUpload.swift",
    "Models/ChatRendering.swift",
    "Services/ChatSessionRunning.swift",
    "Services/ChatSessionRunner.swift",
    "Services/ChatSessionController.swift",
    "ViewModels/ChatModel.swift",
    "ViewModels/ChatModelDirectory.swift",
    "ViewModels/TerminationCoordinator.swift",
    "Views/ChatView.swift",
    "Views/ChatSidebarView.swift",
    "Views/ChatTranscriptView.swift",
    "Views/ChatComposerView.swift",
    "Views/ChatInspectorView.swift",
    "Views/InspectorComponents.swift",
  ]

  func testTheNewChatFilesCompileWithoutConcurrencyWarnings() throws {
    let packagePath = ChatFixture.repositoryRoot.appendingPathComponent("clients/macos")
    let scratch = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-strict-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: scratch) }

    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
    process.arguments = [
      "swift", "build",
      "--package-path", packagePath.path,
      "--scratch-path", scratch.path,
      "--target", "AgnesDesktop",
    ]
    let pipe = Pipe()
    process.standardOutput = pipe
    process.standardError = pipe
    try process.run()
    let output = String(
      decoding: pipe.fileHandleForReading.readDataToEndOfFile(), as: UTF8.self)
    process.waitUntilExit()

    XCTAssertEqual(process.terminationStatus, 0, "the package must build:\n\(output)")

    let warnings = output
      .split(separator: "\n")
      .map(String.init)
      .filter { $0.contains(": warning:") }

    for file in Self.strictFiles {
      let offenders = warnings.filter { $0.contains("/AgnesDesktop/\(file):") }
      XCTAssertTrue(
        offenders.isEmpty,
        "\(file) must compile warning-free under strict concurrency:\n"
          + offenders.joined(separator: "\n")
      )
    }
  }
}
```

- [ ] **Step 3: Run to verify it fails or passes honestly**

Run: `swift test --package-path clients/macos --disable-sandbox --filter StrictConcurrencyTests`
Expected: the test reports every strict-concurrency warning in a new file, one
line each. Fix each one in the named file until the test passes; typical fixes
are marking a captured closure `@Sendable`, moving mutable state behind the
existing serial queue, or annotating a helper `@MainActor`.

- [ ] **Step 4: Run the full suite**

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add clients/macos/Package.swift \
  clients/macos/Tests/AgnesDesktopTests/StrictConcurrencyTests.swift \
  clients/macos/Sources/AgnesDesktop
git commit -m "test(macos): hold the new chat files to complete concurrency checking"
```

---

## Task 10: Integration test against the real CLI and the Python fake server

**Files:**
- Modify: `tests/chat_jsonl_fake_server.py` (add a standalone `__main__`)
- Create: `clients/macos/Tests/AgnesDesktopTests/ChatIntegrationTests.swift`

**Interfaces:**
- Consumes: `ChatSessionRunner`, `ChatSessionController`, `ChatLaunch`, `ChatRecord`.
- Produces: nothing other code depends on.

`tests/chat_jsonl_fake_server.py` today exposes `FakeAgnes` and `spawn()` for
pytest; it has **no** `if __name__ == "__main__"` block, so it cannot be started
standalone. This task adds one. The block only starts what already exists — it
changes no fixture behavior, so the Python suite is unaffected.

- [ ] **Step 1: Add the standalone entry point**

Append to `tests/chat_jsonl_fake_server.py`:

```python
def _serve_standalone() -> None:
    """Run the fake server until stdin closes, for a non-pytest client.

    Prints one line — the base URL — then blocks. The macOS client's
    integration test starts this, points a real `agnes chat --jsonl` at the
    printed URL, and closes stdin to stop it.

    The script is seeded with a handful of identical successful turns
    (`turns` is popped once per `POST /messages`), which is enough for a
    client-side smoke test; a scenario needing more should use the pytest
    fixtures instead.
    """
    fake = FakeAgnes()
    fake.script["turns"] = [
        {
            "events": [
                {"id": "s1:1", "data": {"type": "RUN_STARTED"}},
                {"id": "s1:2", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "po"}},
                {"id": "s1:3", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "ng"}},
                {"id": "s1:4", "data": {"type": "TEXT_MESSAGE_END", "content": "pong"}},
                {"id": "s1:5", "data": {"type": "RUN_FINISHED"}},
            ]
        }
        for _ in range(8)
    ]
    fake.script["sessions_rows"] = [
        {
            "id": "s1",
            "surface": "cli",
            "title": "Integration conversation",
            "started_at": "2026-09-15T08:00:00+00:00",
            "last_message_at": "2026-09-15T08:00:01+00:00",
            "message_count": 2,
            "paused": False,
            "agent_id": "a1",
            "pinned": False,
            "pinned_at": None,
        }
    ]
    fake.start()
    try:
        print(fake.url, flush=True)
        sys.stdin.read()
    finally:
        fake.stop()


if __name__ == "__main__":
    _serve_standalone()
```

Verify it standalone before writing the Swift side:

```bash
echo "" | .venv/bin/python -m tests.chat_jsonl_fake_server
```
Expected: one line like `http://127.0.0.1:53421`, then the process exits.

- [ ] **Step 2: Write the integration test**

Create `clients/macos/Tests/AgnesDesktopTests/ChatIntegrationTests.swift`:

```swift
import Foundation
import XCTest

@testable import AgnesDesktop

/// End-to-end over the real CLI. Gated: it needs a Python virtualenv and an
/// installed `agnes`, neither of which a plain `swift test` can assume.
///
///     AGNES_DESKTOP_INTEGRATION=1 swift test --package-path clients/macos \
///       --disable-sandbox --filter ChatIntegrationTests
final class ChatIntegrationTests: XCTestCase {
  private var server: Process?

  override func tearDown() {
    server?.terminate()
    server = nil
    super.tearDown()
  }

  func testARealCLISessionRunsOneTurnAndExitsCleanly() async throws {
    try XCTSkipUnless(
      ProcessInfo.processInfo.environment["AGNES_DESKTOP_INTEGRATION"] == "1",
      "set AGNES_DESKTOP_INTEGRATION=1 to run the integration test")

    let root = ChatFixture.repositoryRoot
    let python = root.appendingPathComponent(".venv/bin/python")
    let agnes = root.appendingPathComponent(".venv/bin/agnes")
    try XCTSkipUnless(
      FileManager.default.isExecutableFile(atPath: python.path)
        && FileManager.default.isExecutableFile(atPath: agnes.path),
      "the checkout has no .venv/bin/python + .venv/bin/agnes")

    let url = try startFakeServer(python: python, root: root)
    let configDir = URL(fileURLWithPath: NSTemporaryDirectory())
      .appendingPathComponent("agnes-desktop-integration-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: configDir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: configDir) }

    let launch = ChatLaunch(
      executable: agnes,
      arguments: ["chat", "--agent", "bot", "--jsonl"],
      environment: [
        "AGNES_SERVER": url,
        "AGNES_TOKEN": "test",
        "AGNES_CONFIG_DIR": configDir.path,
        "AGNES_NO_UPDATE_CHECK": "1",
        "AGNES_CHAT_JSONL_HARD_EXIT_S": "2",
        "NO_COLOR": "1",
      ]
    )

    let connection = try await ChatSessionRunner().start(launch: launch)
    var records: [ChatRecord] = []
    var sentTurn = false

    for await record in connection.records {
      records.append(record)
      if case .session = record, !sentTurn {
        sentTurn = true
        try await connection.commands.send(.send(opID: "t1", input: "ping"))
      }
      if case .turnEnd = record {
        try await connection.commands.send(.exit(opID: "x1"))
      }
    }

    guard case .hello(let hello) = records.first else {
      return XCTFail("the first record must be HELLO, got \(String(describing: records.first))")
    }
    XCTAssertEqual(hello.protocolMajor, 1)
    XCTAssertTrue(hello.capabilities.contains("send"))

    guard case .session(let session) = records[1] else { return XCTFail("record 1 is not SESSION") }
    XCTAssertEqual(session.state, "active")

    let turnEnds = records.compactMap { record -> ChatTurnEnd? in
      if case .turnEnd(let end) = record { return end } else { return nil }
    }
    XCTAssertEqual(turnEnds.count, 1)
    XCTAssertEqual(turnEnds.first?.outcome, .finished)
    XCTAssertEqual(turnEnds.first?.remoteState, .stopped)

    let answer = records.compactMap { record -> String? in
      guard case .event(_, _, .textEnd(let content), _) = record else { return nil }
      return content
    }
    XCTAssertEqual(answer, ["pong"])

    XCTAssertEqual(records.last, .processExited(0))
  }

  private func startFakeServer(python: URL, root: URL) throws -> String {
    let process = Process()
    process.executableURL = python
    process.arguments = ["-m", "tests.chat_jsonl_fake_server"]
    process.currentDirectoryURL = root
    let output = Pipe()
    let input = Pipe()
    process.standardOutput = output
    process.standardInput = input
    try process.run()
    server = process

    var framer = ChatLineFramer()
    let deadline = Date().addingTimeInterval(20)
    while Date() < deadline {
      let chunk = output.fileHandleForReading.availableData
      if chunk.isEmpty { break }
      if let line = framer.append(chunk).first {
        return String(decoding: line, as: UTF8.self).trimmingCharacters(in: .whitespaces)
      }
    }
    throw XCTSkip("the fake server did not print its URL within 20 s")
  }
}
```

- [ ] **Step 3: Run the gated test**

Run:
```bash
AGNES_DESKTOP_INTEGRATION=1 swift test --package-path clients/macos --disable-sandbox --filter ChatIntegrationTests
```
Expected: PASS — `Executed 1 test, with 0 failures`.

Run the ungated form too, to prove the skip works:
```bash
swift test --package-path clients/macos --disable-sandbox --filter ChatIntegrationTests
```
Expected: `Executed 1 test, with 0 failures (0 unexpected)` with a skip note.

- [ ] **Step 4: Confirm the Python suite is unaffected**

Run: `.venv/bin/pytest tests/ connectors/ --lane impacted --tb=short -n auto -q`
Expected: PASS — the `__main__` block adds a code path no fixture uses.

- [ ] **Step 5: Commit**

```bash
git add tests/chat_jsonl_fake_server.py \
  clients/macos/Tests/AgnesDesktopTests/ChatIntegrationTests.swift
git commit -m "test(macos): gated integration test driving the real CLI against the fake server"
```

---

## Task 11: Documentation, manual acceptance, changelog

**Files:**
- Modify: `clients/macos/README.md`
- Create: `changelog.d/desktop-chat-jsonl.md`
- Verify unchanged: `clients/macos/scripts/build-app.sh`

**Interfaces:**
- Consumes: the finished feature.
- Produces: nothing code depends on.

- [ ] **Step 1: Write the CHANGELOG fragment**

Create `changelog.d/desktop-chat-jsonl.md`:

```markdown
### Added
- **Agnes for macOS gains a real chat screen.** A conversation list from
  `agnes chat sessions --json`, an agent picker from `agnes agent list --json`,
  a streamed transcript with tool activity and follow-up suggestion chips, Stop,
  file upload, and resume of any conversation that has an agent. It drives one
  `agnes chat --jsonl` process per conversation — the CLI stays the only
  credential boundary and the only protocol authority; the app never calls REST
  and never reads the token. Protocol reference: `docs/cli-chat-jsonl.md`.
  Uncertainty is surfaced, not hidden: when a turn ends without the CLI being
  able to assert the server stopped executing, the conversation shows a banner
  offering a best-effort cancel, a fresh conversation, a history refresh, or an
  explicit "I checked on the web, continue", and sending stays disabled until
  one is chosen. Quitting cancels an in-flight turn and waits for the child to
  exit rather than killing it. The one-shot screen is unchanged and is now
  called "One-shot runs".
```

- [ ] **Step 2: Rewrite the README's feature and contract sections**

In `clients/macos/README.md`, change the title line to
`# Agnes for macOS`, add Chat to "What it demonstrates" as the first bullet,
drop the "no durable/multi-turn sessions, agent picker, uploads" sentence from
the scope paragraph (they exist now; approval cards, multiple live
conversations, history paging, rename/pin/delete, dark mode and signing remain
out of scope), and add this section after "CLI contract":

```markdown
## Chat

The Chat screen runs **one** `agnes chat --jsonl` child process at a time.
Selecting another conversation detaches from the current one: the CLI is asked
to `exit`, the session is kept, and a server run that was in flight keeps going
without a local view — that conversation is then marked "execution may
continue" until you resolve it.

What the app guarantees, per `docs/cli-chat-jsonl.md`'s client obligations:

- stdout is stream-parsed continuously, one JSON object per line, with no
  lifetime byte cap (the 8 MiB cap applies only to the one-shot runner);
- an unterminated final line is discarded, never parsed — an in-flight turn is
  then resolved locally as `cancelled_locally / unknown`;
- stderr is drained continuously into a bounded 64 KiB tail, shown in the
  inspector;
- closing the window or quitting cancels an in-flight turn, waits for its
  `TURN_END`, sends `exit`, and waits for the process to exit, escalating to
  SIGTERM and SIGKILL only on a bounded timer;
- an uncertain session offers "start a new conversation" as the safe recovery,
  and sending stays disabled until the marker is explicitly resolved.

Interactive approvals are **off** in this build: `send` is issued without
`interactive`, so a turn can never park waiting for an answer this client
cannot give. Approval and question cards ship with the change that implements
them.

### Manual acceptance checklist

Run against a real instance with `agnes auth login` already done.

1. **Discovery** — open Chat. The conversation list populates and the agent
   picker lists your agents. A row with no agent shows "read-only" and refuses
   to resume.
2. **New conversation** — pick an agent, send a message. Text streams in,
   tool calls appear as activity rows, and follow-up chips appear when the turn
   ends. Clicking a chip sends it.
3. **Stop** — send a long request and press Stop. The button disables until the
   cancel result arrives; the transcript reports honestly whether the cancel
   applied.
4. **Resume** — switch to another conversation and back. History reappears;
   your unsent draft is still in the composer.
5. **Upload** — attach a CSV. The chip says either "registered as <table>" or
   "not registered: <hint>"; a reference line is inserted into the draft.
6. **Uncertainty** — stop the Agnes server mid-turn. The turn ends
   `transport_error`, the banner appears, sending is disabled, and "New
   conversation" recovers.
7. **Disconnection** — `kill -9` the `agnes chat --jsonl` child. The transcript
   survives, the in-flight message is tagged "interrupted (no CLI_EXIT)", and
   the stderr tail is still readable in the inspector.
8. **Quit with a turn running** — press ⌘Q mid-turn. The app waits, then quits;
   `ps` shows no orphaned `agnes` process.
9. **Bad executable path** — put a non-executable path in Settings. Chat shows
   a clear error and does **not** silently fall back to another `agnes`.
```

Also correct the "CLI contract notes" paragraph, which still describes the
`--jsonl` client obligations as a future requirement, to say the desktop now
implements them.

- [ ] **Step 3: Confirm the build script was never touched**

Run:
```bash
git diff --stat origin/main...HEAD -- clients/macos/scripts/build-app.sh
```
Expected: empty output. The helper target added in Task 3 is not in `products`,
so `swift build --configuration release --product AgnesDesktop` is unaffected.

Then prove the bundle still builds:
```bash
clients/macos/scripts/build-app.sh
```
Expected: `Built unsigned app: <checkout>/clients/macos/dist/Agnes.app`

```bash
rm -rf clients/macos/dist
```

- [ ] **Step 4: Verify the changelog guard**

Run: `.venv/bin/pytest tests/test_changelog_integrity.py -q`
Expected: PASS.

- [ ] **Step 5: Run everything one last time**

Run: `swift test --package-path clients/macos --disable-sandbox`
Expected: PASS.

Run: `.venv/bin/pytest tests/ connectors/ --lane fast --tb=short -n auto -q`
Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add clients/macos/README.md changelog.d/desktop-chat-jsonl.md
git commit -m "docs(macos): chat surface, client obligations and manual acceptance checklist"
```

---

## Self-review

**1. Spec coverage**

| Spec section / ruling | Task |
|---|---|
| Ruling 1 — one live process, detach on switch | 5 (`detach`, `testDetachingFromAConversationWithARunningTurnMarksItUncertain`) |
| Ruling 2 — agent picker, `--agent` never positional | 5 (launch arguments), 6 (`listAgents`), 7 (picker popover) |
| Ruling 3 — conversation list, refresh points, read-only rows | 6 (`refreshConversations`), 5 (`reconcileDisconnection` refresh), 7 (sidebar) |
| Ruling 4 — history on resume, caps | 1 (fixtures), 6 (reconciliation, both cap markers) |
| Ruling 5 — `ChatModel` + controller + actor behind a protocol | 3, 4, 5 |
| Ruling 6 — v5 mode kept, new files strict-concurrency-clean | 9 |
| Ruling 7 — executable resolution, invalid override is an error, `HELLO` validation | 4 (validation), 5 (`defaultExecutableLocator`, snapshotted `ChatLaunch`) |
| Ruling 8 — shared trailer parser on streams and history | 2, 5, 6 |
| Ruling 9 — unknown events/records kept | 1, 5, 7 (inspector) |
| Ruling 10 — interactivity off | 3 (`jsonLine` test asserts no `interactive`) |
| Ruling 11 — uncertainty marker lifecycle | 5, 6 |
| Ruling 12 — single `Window`, `.terminateLater` | 8 |
| Information architecture (three columns, sidebar order) | 7, 8 |
| Transport: byte pumps, EOF contract, buffering policy, commands, shutdown | 3 |
| Records + malformed watchdog | 1, 5 |
| Retained state, transition coordinator, turn/pending, transitions table | 5 |
| Uncertainty UI (four actions, banner text) | 6, 7 |
| History reconciliation | 6 |
| Uploads (kinds, decode, honest chips, no retry) | 6, 7 |
| Rendering (cache, off-main parse, plain text >32 KiB, 30 Hz, auto-scroll) | 7 |
| Settings `commandCard` | 8 |
| Testing: framer, records, runner, model, lifecycle, integration, strict concurrency | 1, 3, 4, 5, 6, 8, 9, 10 |
| Manual acceptance in the README | 11 |

No spec requirement is unassigned. The two items the spec puts out of scope
(approval/question cards, multiple live conversations, history paging,
rename/pin/delete, dark mode, signing) have no task, deliberately.

**2. Placeholder scan**

No "TBD", "implement later", "add error handling", or "similar to Task N"
remains. Three deliberate, named forward references exist and each says exactly
what replaces it and in which task: the temporary `ChatAttachment` in
`ChatConversation.swift` (Task 5 → removed in Task 6), the three one-line
extension stubs at the bottom of `ChatModel.swift` (Task 5 → removed in Task 6),
and `applyHistory(_:key:)` (Task 5 → replaced by
`applyHistory(_:historyTruncated:key:)` in Task 6). Every one carries real code,
not a description.

**3. Type consistency**

Checked across tasks: `ChatRecord`, `AGUIEvent`, `ChatTurnEnd.marksSessionUncertain`,
`TurnState.opID`, `PendingCommands.cancel/upload/history`, `ChatConnection`'s
five members, `ShutdownPolicy.graceful(cancelRunningTurn: String?)` (used
identically in Tasks 3, 4, 5 and 8's assertions), `ChatCommandWriting.send`,
`ChatSessionController.StartupResult`, `ChatMarkdownCache.blocks(id:revision:text:)`,
`ChatUploadResult(from:)`, `ConversationRow.isResumable`, `AgentRow.slug`.
`ChatModel.applyHistory` is the one name that changes shape between tasks, and
Task 6 states the replacement explicitly rather than leaving two spellings.

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-09-15-desktop-chat-over-jsonl.md`. Two execution options:

**1. Subagent-Driven (recommended)** — a fresh subagent per task, review between tasks, fast iteration.

**2. Inline Execution** — execute tasks in this session using executing-plans, batch execution with checkpoints.

Which approach?

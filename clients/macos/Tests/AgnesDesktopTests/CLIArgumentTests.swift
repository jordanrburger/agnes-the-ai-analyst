import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

/// Records every invocation so the adapter's argument arrays are asserted
/// exactly — a wrong flag order or a missing `--json` is a silent failure at
/// runtime otherwise.
final class RecordingProcessRunner: AgnesCLIProcessRunning, @unchecked Sendable {
  private let lock = NSLock()
  private var _invocations: [[String]] = []
  private var _stdout = "{}"
  private var _exitCode: Int32 = 0
  private var _stderr = ""

  var invocations: [[String]] { lock.withLock { _invocations } }
  var stdout: String {
    get { lock.withLock { _stdout } }
    set { lock.withLock { _stdout = newValue } }
  }
  var exitCode: Int32 {
    get { lock.withLock { _exitCode } }
    set { lock.withLock { _exitCode = newValue } }
  }
  var stderr: String {
    get { lock.withLock { _stderr } }
    set { lock.withLock { _stderr = newValue } }
  }

  func run(
    requestID: UUID, executable: URL, arguments: [String], environment: [String: String]
  ) async throws -> AgnesCLIProcessOutput {
    lock.withLock { _invocations.append(arguments) }
    return AgnesCLIProcessOutput(
      exitCode: exitCode, standardOutput: stdout, standardError: stderr)
  }

  func cancel(requestID: UUID) {}
  func cancelAll() {}
}

final class CLIArgumentTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  /// `--filter` is repeatable, never comma-joined — a joined value like
  /// `"kind=data_package,not_added"` reads its kind as the whole
  /// `"data_package,not_added"` string server-side, which the closed
  /// vocabulary does not recognize.
  func testLibraryListBuildsEveryFlag() async throws {
    let runner = RecordingProcessRunner()
    runner.stdout = try CLIFixture.text("handauthored_library_list")
    let client = AgnesCLIClient(runner: runner)

    _ = try await client.libraryList(
      executable: executable,
      query: LibraryQuery(
        tab: "knowledge", section: "data_package", query: "crm",
        filters: [.kind("data_package"), .notAdded], sort: .nameAsc, inStack: true,
        limit: 50, cursor: "c1"))

    XCTAssertEqual(
      try XCTUnwrap(runner.invocations.first),
      [
        "library", "list", "--tab", "knowledge", "--section", "data_package",
        "--query", "crm", "--filter", "kind=data_package", "--filter", "not_added",
        "--sort", "name_asc", "--in-stack", "--limit", "50", "--cursor", "c1", "--json",
      ])
  }

  /// `.yours`/`.shared` are two independent tokens, each its own
  /// `--filter` pair — never joined, and never the old combined
  /// `.yoursOrShared` (which the server's `all(...)` intersection could
  /// never satisfy: `yours` and `shared` partition a disjoint ownership
  /// set).
  func testLibraryListSendsYoursAndSharedAsSeparateRepeatedFilters() async throws {
    let runner = RecordingProcessRunner()
    runner.stdout = try CLIFixture.text("handauthored_library_list")
    let client = AgnesCLIClient(runner: runner)

    _ = try await client.libraryList(
      executable: executable, query: LibraryQuery(filters: [.yours, .shared]))

    XCTAssertEqual(
      try XCTUnwrap(runner.invocations.first),
      ["library", "list", "--filter", "shared", "--filter", "yours", "--json"])
  }

  /// A kind token and an ownership token together are NOT disjoint
  /// (`_row_matches_filter` tests `_wire_kind` for one, `ownership` for
  /// the other) — one kind token and one ownership token at a time is
  /// fine — so `AgnesCLIProviding` (the low-level argument builder,
  /// which does not itself enforce facet exclusivity — see
  /// `LibraryBrowseModel.toggle` for that) must still send both when
  /// asked.
  func testLibraryListSendsAKindAndAnOwnershipTokenTogether() async throws {
    let runner = RecordingProcessRunner()
    runner.stdout = try CLIFixture.text("handauthored_library_list")
    let client = AgnesCLIClient(runner: runner)

    _ = try await client.libraryList(
      executable: executable, query: LibraryQuery(filters: [.kind("skill"), .yours]))

    XCTAssertEqual(
      try XCTUnwrap(runner.invocations.first),
      ["library", "list", "--filter", "kind=skill", "--filter", "yours", "--json"])
  }

  func testConversationCommandsBuildTheirArguments() async throws {
    let runner = RecordingProcessRunner()
    runner.stdout = #"{"id":"s1","title":"Renamed","pinned":true,"archived":false}"#
    let client = AgnesCLIClient(runner: runner)

    _ = try await client.pinConversation(executable: executable, conversationID: "s1", pinned: true)
    _ = try await client.renameConversation(
      executable: executable, conversationID: "s1", title: "Renamed")
    _ = try await client.setConversationArchived(
      executable: executable, conversationID: "s1", archived: true)
    try await client.deleteConversation(
      executable: executable, conversationID: "s1", permanent: true)

    XCTAssertEqual(
      runner.invocations,
      [
        ["chat", "sessions", "pin", "s1", "--json"],
        ["chat", "sessions", "rename", "--json", "--", "s1", "Renamed"],
        ["chat", "sessions", "archive", "s1", "--json"],
        ["chat", "sessions", "delete", "s1", "--permanent", "--json"],
      ])
  }

  /// Spec 5.8: `not_signed_in` and `credential_expired` are shared typed
  /// errors every command can answer, and the desktop maps both to one state.
  func testTypedAuthErrorIsSurfacedAsSuch() async throws {
    let runner = RecordingProcessRunner()
    runner.exitCode = 1
    runner.stdout = ""
    runner.stderr = #"{"error":"credential_expired","message":"Your Agnes credential expired."}"#
    let client = AgnesCLIClient(runner: runner)

    do {
      _ = try await client.whoami(executable: executable)
      XCTFail("expected a typed error")
    } catch let error as AgnesCLIError {
      XCTAssertEqual(error, .typed(code: "credential_expired", message: "Your Agnes credential expired."))
      XCTAssertTrue(error.isAuthenticationFailure)
    }
  }

  func testUnknownSubcommandBecomesCommandUnavailable() async throws {
    let runner = RecordingProcessRunner()
    runner.exitCode = 2
    runner.stderr = "Usage: agnes chat [OPTIONS] COMMAND [ARGS]...\nError: No such command 'suggestions'."
    let client = AgnesCLIClient(runner: runner)

    do {
      _ = try await client.chatSuggestions(executable: executable)
      XCTFail("expected a typed error")
    } catch let error as AgnesCLIError {
      XCTAssertTrue(error.isCommandUnavailable)
    }
  }

  // MARK: - Chat session commands

  /// `agnes chat sessions [--archived|--all] [--limit] [--cursor] --json`.
  func testListChatSessionsBuildsScopeLimitAndCursorFlags() async throws {
    let cases: [(scope: ChatSessionScope, limit: Int?, cursor: String?, expected: [String])] = [
      (.active, nil, nil, ["chat", "sessions", "--json"]),
      (.archived, nil, nil, ["chat", "sessions", "--archived", "--json"]),
      (.all, nil, nil, ["chat", "sessions", "--all", "--json"]),
      (
        .archived, 10, "c2",
        ["chat", "sessions", "--archived", "--limit", "10", "--cursor", "c2", "--json"]
      ),
    ]
    for testCase in cases {
      let runner = RecordingProcessRunner()
      runner.stdout = "[]"
      let client = AgnesCLIClient(runner: runner)
      _ = try await client.listChatSessions(
        executable: executable, scope: testCase.scope, limit: testCase.limit,
        cursor: testCase.cursor)
      XCTAssertEqual(runner.invocations.first, testCase.expected, "\(testCase.scope)")
    }
  }

  /// `agnes chat sessions --json` may answer either the legacy bare array
  /// or the paged `{"sessions": [...], "next_cursor": ...}` object; both
  /// must parse into rows.
  func testParseChatSessionsAcceptsLegacyArrayAndPagedShape() throws {
    let legacy = #"[{"id":"s1"}]"#
    XCTAssertEqual(try AgnesCLIOutputParser.parseChatSessions(legacy).map(\.id), ["s1"])

    let paged = #"{"sessions":[{"id":"s2"},{"id":"s3"}],"next_cursor":"c9"}"#
    XCTAssertEqual(try AgnesCLIOutputParser.parseChatSessions(paged).map(\.id), ["s2", "s3"])
  }

  /// The typed-error wire shape is exactly `{"error": "<code>", "message":
  /// "..."}` at top level. Pinned per code by a
  /// `handauthored_typed_error_<code>.json` fixture.
  func testTypedErrorWireShapeIsPinnedPerCode() async throws {
    let cases: [(fixture: String, code: String, isAuth: Bool)] = [
      ("handauthored_typed_error_not_signed_in", "not_signed_in", true),
      ("handauthored_typed_error_credential_expired", "credential_expired", true),
      ("handauthored_typed_error_unsupported_action", "unsupported_action", false),
      ("handauthored_typed_error_not_found", "not_found", false),
      ("handauthored_typed_error_busy", "busy", false),
    ]
    for testCase in cases {
      let runner = RecordingProcessRunner()
      runner.exitCode = 1
      runner.stdout = ""
      runner.stderr = try CLIFixture.text(testCase.fixture)
      let client = AgnesCLIClient(runner: runner)

      do {
        _ = try await client.whoami(executable: executable)
        XCTFail("expected a typed error for \(testCase.code)")
      } catch let error as AgnesCLIError {
        guard case .typed(let code, let message) = error else {
          XCTFail("\(testCase.code): expected .typed, got \(error)")
          continue
        }
        XCTAssertEqual(code, testCase.code)
        XCTAssertFalse(message.isEmpty)
        XCTAssertEqual(error.isAuthenticationFailure, testCase.isAuth, testCase.code)
      }
    }
  }

  /// No fallback shapes. A nested `{"error": {"code": ...}}` object — not a
  /// top-level string `error` — must NOT be recognised as a typed error; it
  /// falls back to the untyped `.commandFailed`.
  func testNestedErrorShapeIsNotRecognisedAsTyped() async throws {
    let runner = RecordingProcessRunner()
    runner.exitCode = 1
    runner.stdout = ""
    runner.stderr = #"{"error": {"code": "not_signed_in"}, "message": "nested, not supported"}"#
    let client = AgnesCLIClient(runner: runner)

    do {
      _ = try await client.whoami(executable: executable)
      XCTFail("expected an error")
    } catch let error as AgnesCLIError {
      guard case .commandFailed = error else {
        XCTFail("expected the untyped fallback, got \(error)")
        return
      }
      XCTAssertFalse(error.isAuthenticationFailure)
    }
  }

  /// Every argument array this adapter builds, asserted from one table.
  /// `RecordingProcessRunner` records the array before the client
  /// attempts to parse `stdout`, so a row's return type does not matter —
  /// a parse failure against the default `"{}"` stdout is swallowed with
  /// `try?`.
  func testTheHelpProbeAnswersOnlyWhenTheCLIIsDefinite() async throws {
    let runner = RecordingProcessRunner()
    let client = AgnesCLIClient(runner: runner)
    let path = ["notifications", "count"]

    runner.stdout = " Usage: agnes notifications count [OPTIONS]"
    let named = try await client.commandAvailable(executable: executable, path: path)
    XCTAssertTrue(named)

    runner.stdout = " Usage: agnes chat _repl [OPTIONS] [slug]"
    let repl = try await client.commandAvailable(executable: executable, path: ["chat", "conversations"])
    XCTAssertFalse(repl, "an older chat group routes the unknown word to its REPL")

    runner.stdout = ""
    runner.exitCode = 2
    runner.stderr = "Error: No such command 'count'."
    let missing = try await client.commandAvailable(executable: executable, path: path)
    XCTAssertFalse(missing)

    runner.stderr = "Error: Got unexpected extra argument (x)"
    do {
      _ = try await client.commandAvailable(executable: executable, path: path)
      XCTFail("another exit 2 is not proof the command is missing")
    } catch {
      XCTAssertEqual(
        error as? AgnesCLIError,
        .commandFailed(exitCode: 2, standardError: "Error: Got unexpected extra argument (x)"))
    }

    runner.exitCode = 0
    runner.stderr = ""
    runner.stdout = "Traceback (most recent call last):"
    do {
      _ = try await client.commandAvailable(executable: executable, path: path)
      XCTFail("help output without a usage line is not an answer")
    } catch {
      XCTAssertEqual(
        error as? AgnesCLIError,
        .typed(code: AgnesCLIClient.probeInconclusiveCode, message: "The help output named no command."))
    }
  }

  func testEveryArgumentArrayIsBuiltExactly() async throws {
    struct Case {
      let name: String
      let expected: [String]
      let invoke: (AgnesCLIClient) async throws -> Void
    }

    let uploadURL = URL(fileURLWithPath: "/tmp/upload.csv")
    let destinationURL = URL(fileURLWithPath: "/tmp/out.bin")
    let executable = self.executable

    let cases: [Case] = [
      Case(name: "whoami", expected: ["whoami", "--json"]) {
        _ = try await $0.whoami(executable: executable)
      },
      Case(name: "status", expected: ["status", "--json"]) {
        _ = try await $0.status(executable: executable)
      },
      Case(name: "authStatus", expected: ["auth", "status", "--json"]) {
        _ = try await $0.authStatus(executable: executable)
      },
      Case(name: "authLogin", expected: ["auth", "login"]) {
        try await $0.authLogin(executable: executable)
      },
      Case(
        name: "authLogin with a target",
        expected: [
          "--profile", "work", "auth", "login", "--server", "https://agnes.example.com", "--replace",
        ]
      ) {
        try await $0.authLogin(
          executable: executable,
          target: SignInTarget(
            server: try InstanceOrigin.parse("https://agnes.example.com").get(),
            profile: "work", replace: true))
      },
      Case(name: "authLogout", expected: ["auth", "logout", "--json"]) {
        _ = try await $0.authLogout(executable: executable)
      },
      Case(name: "libraryList (minimal)", expected: ["library", "list", "--json"]) {
        _ = try await $0.libraryList(executable: executable, query: LibraryQuery())
      },
      Case(name: "libraryShow", expected: ["library", "show", "data_package", "crm", "--json"]) {
        _ = try await $0.libraryShow(executable: executable, kind: "data_package", id: "crm")
      },
      Case(name: "libraryAdd", expected: ["library", "add", "data_package", "crm", "--json"]) {
        _ = try await $0.libraryAdd(executable: executable, kind: "data_package", id: "crm")
      },
      Case(
        name: "libraryRemove", expected: ["library", "remove", "data_package", "crm", "--json"]
      ) {
        _ = try await $0.libraryRemove(executable: executable, kind: "data_package", id: "crm")
      },
      Case(name: "libraryUpload", expected: ["library", "upload", uploadURL.path, "--json"]) {
        _ = try await $0.libraryUpload(executable: executable, file: uploadURL)
      },
      Case(name: "chatSuggestions", expected: ["chat", "suggestions", "--json"]) {
        _ = try await $0.chatSuggestions(executable: executable)
      },
      Case(name: "conversationFiles", expected: ["chat", "sessions", "files", "s1", "--json"]) {
        _ = try await $0.conversationFiles(executable: executable, conversationID: "s1")
      },
      // --force is always sent — the NSSavePanel the destination came from
      // has already asked the user to confirm replacing an existing file,
      // so this is that consent taking effect.
      Case(
        name: "downloadConversationFile",
        expected: [
          "chat", "sessions", "files", "download", "s1", "f1", "--to", destinationURL.path,
          "--force",
        ]
      ) {
        try await $0.downloadConversationFile(
          executable: executable, conversationID: "s1", fileID: "f1", to: destinationURL)
      },
      Case(name: "chatTranscriptMarkdown", expected: ["chat", "transcript", "s1"]) {
        _ = try await $0.chatTranscriptMarkdown(executable: executable, conversationID: "s1")
      },
      Case(name: "chatTranscriptMessages", expected: ["chat", "transcript", "s1", "--json"]) {
        _ = try await $0.chatTranscriptMessages(executable: executable, conversationID: "s1")
      },
      Case(
        name: "pinConversation(pinned: true)",
        expected: ["chat", "sessions", "pin", "s1", "--json"]
      ) {
        _ = try await $0.pinConversation(executable: executable, conversationID: "s1", pinned: true)
      },
      Case(
        name: "pinConversation(pinned: false)",
        expected: ["chat", "sessions", "unpin", "s1", "--json"]
      ) {
        _ = try await $0.pinConversation(
          executable: executable, conversationID: "s1", pinned: false)
      },
      Case(
        name: "renameConversation",
        expected: ["chat", "sessions", "rename", "--json", "--", "s1", "New title"]
      ) {
        _ = try await $0.renameConversation(
          executable: executable, conversationID: "s1", title: "New title")
      },
      Case(
        name: "setConversationArchived(archived: true)",
        expected: ["chat", "sessions", "archive", "s1", "--json"]
      ) {
        _ = try await $0.setConversationArchived(
          executable: executable, conversationID: "s1", archived: true)
      },
      Case(
        name: "setConversationArchived(archived: false)",
        expected: ["chat", "sessions", "unarchive", "s1", "--json"]
      ) {
        _ = try await $0.setConversationArchived(
          executable: executable, conversationID: "s1", archived: false)
      },
      Case(
        name: "deleteConversation",
        expected: ["chat", "sessions", "delete", "s1", "--permanent", "--json"]
      ) {
        try await $0.deleteConversation(executable: executable, conversationID: "s1", permanent: true)
      },
      Case(name: "agentCards", expected: ["agent", "list", "--json"]) {
        _ = try await $0.agentCards(executable: executable)
      },
      Case(name: "search", expected: ["search", "--limit", "10", "--json", "--", "term"]) {
        _ = try await $0.search(executable: executable, term: "term", limit: 10)
      },
      Case(name: "commandAvailable", expected: ["chat", "conversations", "--help"]) {
        _ = try await $0.commandAvailable(executable: executable, path: ["chat", "conversations"])
      },
      Case(name: "agentConversations", expected: ["chat", "conversations", "--json"]) {
        _ = try await $0.agentConversations(executable: executable)
      },
      Case(
        name: "agentThreads",
        expected: ["chat", "topics", "--closed", "--cursor", "c1", "--json", "--", "bot"]
      ) {
        _ = try await $0.agentThreads(
          executable: executable, agentSlug: "bot", closed: true, cursor: "c1")
      },
      Case(
        name: "createTopic", expected: ["chat", "topic", "new", "--json", "--", "bot", "-Plans"]
      ) {
        _ = try await $0.createTopic(executable: executable, agentSlug: "bot", title: "-Plans")
      },
      Case(
        name: "renameTopic", expected: ["chat", "topic", "rename", "--json", "--", "t1", "Q3"]
      ) {
        try await $0.renameTopic(executable: executable, topicID: "t1", title: "Q3")
      },
      Case(name: "setTopicClosed", expected: ["chat", "topic", "reopen", "--json", "--", "t1"]) {
        try await $0.setTopicClosed(executable: executable, topicID: "t1", closed: false)
      },
      Case(
        name: "markThreadRead(main)",
        expected: ["chat", "conversation", "read", "--seq", "7", "--json", "--", "bot"]
      ) {
        try await $0.markThreadRead(executable: executable, target: .main(agentSlug: "bot"), seq: 7)
      },
      Case(
        name: "markThreadRead(topic)",
        expected: ["chat", "topic", "read", "--seq", "3", "--json", "--", "t1"]
      ) {
        try await $0.markThreadRead(executable: executable, target: .topic(topicID: "t1"), seq: 3)
      },
      Case(
        name: "notifications",
        expected: ["notifications", "list", "--updates", "--limit", "50", "--before", "c", "--json"]
      ) {
        _ = try await $0.notifications(
          executable: executable, section: .updates, before: "c", limit: 50)
      },
      Case(name: "notificationCounts", expected: ["notifications", "count", "--json"]) {
        _ = try await $0.notificationCounts(executable: executable)
      },
      Case(
        name: "markAllNotificationsRead",
        expected: ["notifications", "read", "--all", "--needs-you", "--json"]
      ) {
        try await $0.markAllNotificationsRead(executable: executable, section: .needsYou)
      },
      Case(name: "markNotificationsSeen", expected: ["notifications", "seen", "--json"]) {
        try await $0.markNotificationsSeen(executable: executable)
      },
      Case(
        name: "editStandingInstruction",
        expected: ["agent", "instructions", "edit", "--json", "--", "bot", "i1", "Be brief"]
      ) {
        _ = try await $0.editStandingInstruction(
          executable: executable, agentSlug: "bot", instructionID: "i1", text: "Be brief")
      },
      Case(
        name: "undoStandingInstruction",
        expected: ["agent", "instructions", "undo", "--json", "--", "bot", "r1"]
      ) {
        try await $0.undoStandingInstruction(executable: executable, agentSlug: "bot", revisionID: "r1")
      },
      Case(name: "channelRail", expected: ["channel", "rail", "--json"]) {
        _ = try await $0.channelRail(executable: executable)
      },
      Case(
        name: "channelThreads",
        expected: ["channel", "thread", "list", "--closed", "--json", "--", "ch_1"]
      ) {
        _ = try await $0.channelThreads(executable: executable, channelID: "ch_1", includeClosed: true)
      },
      Case(
        name: "createChannelThread",
        expected: ["channel", "thread", "create", "--json", "--", "ch_1", "-Q4 pricing"]
      ) {
        _ = try await $0.createChannelThread(executable: executable, channelID: "ch_1", title: "-Q4 pricing")
      },
      Case(
        name: "channelMessages",
        expected: ["channel", "messages", "th_1", "--after-seq", "40", "--limit", "200", "--json"]
      ) {
        _ = try await $0.channelMessages(executable: executable, threadID: "th_1", afterSeq: 40, limit: 200)
      },
      Case(
        name: "postChannelMessage(ask: false)",
        expected: ["channel", "post", "--json", "--", "th_1", "-see above"]
      ) {
        _ = try await $0.postChannelMessage(executable: executable, threadID: "th_1", text: "-see above", ask: false, viaFile: false)
      },
      Case(
        name: "postChannelMessage(ask: true)",
        expected: ["channel", "post", "--json", "--ask", "--", "th_1", "Totals?"]
      ) {
        _ = try await $0.postChannelMessage(executable: executable, threadID: "th_1", text: "Totals?", ask: true, viaFile: false)
      },
      Case(name: "markChannelThreadRead", expected: ["channel", "read", "th_1", "--seq", "7", "--json"]) {
        _ = try await $0.markChannelThreadRead(executable: executable, threadID: "th_1", seq: 7)
      },
      Case(name: "channelTurn(stop)", expected: ["channel", "turn", "--stop", "--json", "--", "turn_1"]) {
        _ = try await $0.channelTurn(executable: executable, turnID: "turn_1", stop: true)
      },
    ]

    for testCase in cases {
      let runner = RecordingProcessRunner()
      let client = AgnesCLIClient(runner: runner)
      _ = try? await testCase.invoke(client)
      XCTAssertEqual(runner.invocations.first, testCase.expected, testCase.name)
    }
  }
}

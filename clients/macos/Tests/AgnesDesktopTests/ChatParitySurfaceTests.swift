import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class ChatParitySurfaceTests: XCTestCase {
  private var runner: FakeChatSessionRunner!
  private var cli: ChatTestCLI!
  private var model: ChatModel!
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  private func hello(capabilities: [String]) -> String {
    let list = capabilities.map { "\"\($0)\"" }.joined(separator: ",")
    return """
      {"type":"HELLO","op_id":null,"protocol":1,"cli_version":"0.102.0",\
      "capabilities":[\(list)],\
      "limits":{"stdin_line_bytes":1048576,"history_messages":200,\
      "message_content_bytes":262144,"event_payload_bytes":4194304}}
      """
  }

  private let session = """
    {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
    "state":"active","resumed":false,"messages":[],"history_truncated":false}
    """

  override func setUp() async throws {
    runner = FakeChatSessionRunner()
    cli = ChatTestCLI()
    let freshRunner = runner!
    model = ChatModel(
      runnerFactory: { freshRunner }, cli: cli,
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
  }

  private func connect(capabilities: [String]) async {
    async let opened: Void = model.openNew(agentSlug: "bot")
    await runner.waitUntilStarted()
    runner.emitLine(hello(capabilities: capabilities))
    runner.emitLine(session)
    await opened
  }

  /// Spec 3.2 + 8: approval and question cards and generated artifacts are
  /// gated on the ops the CLI reports in HELLO.capabilities.
  func testCapabilitiesGateTheApprovalAndArtifactSurfaces() async {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    XCTAssertFalse(model.supports(.approve))
    XCTAssertFalse(model.supports(.answer))
    XCTAssertFalse(model.supports(.artifacts))
    XCTAssertEqual(model.generatedFilesNotice, Vocabulary.chatGeneratedFilesUnavailable)

    _ = await model.disconnect(cancelRunningTurn: false)
    await connect(
      capabilities: [
        "send", "cancel", "upload", "history", "delete", "exit", "approve", "answer", "artifacts",
      ])
    XCTAssertTrue(model.supports(.approve))
    XCTAssertTrue(model.supports(.answer))
    XCTAssertTrue(model.supports(.artifacts))
    XCTAssertNil(model.generatedFilesNotice)
  }

  /// Spec 3.2: Ask again "re-submits the last user message text exactly",
  /// and is disabled while a turn is starting, running or uncertain.
  func testAskAgainResubmitsTheLastUserMessageAndIsGated() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    model.setDraft("what is revenue")
    await model.send()
    await waitUntil { self.model.turn.isActive }

    XCTAssertEqual(model.lastUserMessageText, "what is revenue")
    XCTAssertFalse(model.canAskAgain, "a running turn must not offer Ask again")

    runner.emitLine(
      """
      {"type":"TURN_END","op_id":"\(try XCTUnwrap(model.turn.opID))","outcome":"finished",\
      "request_state":"done","remote_state":"stopped","stream_complete":true,"dropped_records":0,\
      "error":null}
      """)
    await waitUntil { !self.model.turn.isActive }
    XCTAssertTrue(model.canAskAgain)

    await model.askAgain()
    await waitUntil { self.model.turn.isActive }
    let sends = runner.sentCommands().compactMap { command -> String? in
      if case .send(_, let input) = command { return input } else { return nil }
    }
    XCTAssertEqual(sends, ["what is revenue", "what is revenue"])
    XCTAssertTrue(
      model.currentState.attachments.isEmpty, "Ask again re-sends no attachments")
  }

  /// Spec 3.2: Copy transcript fetches the whole thread, never the capped
  /// in-memory history, and shows "Copying…" while it runs.
  func testCopyTranscriptUsesTheCLICommand() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.transcriptMarkdownResult = .success("# Conversation\n\nuser: hi\n")

    let copied = await model.copyTranscript(executable: executable)

    XCTAssertEqual(copied, "# Conversation\n\nuser: hi\n")
    XCTAssertEqual(cli.transcriptRequests, ["s1"])
    XCTAssertFalse(model.isCopyingTranscript)
  }

  /// Spec 3.2: the Files drawer lists uploaded and generated files; without
  /// the `artifacts` capability it shows only the uploaded ones plus a note.
  func testFilesDrawerSplitsUploadedFromGenerated() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.filesResult = .success(
      try AgnesCLIOutputParser.parseConversationFiles(
        CLIFixture.text("handauthored_session_files")))

    await model.refreshFiles(executable: executable)

    XCTAssertEqual(model.uploadedFiles.map(\.id), ["f_1"])
    XCTAssertEqual(model.generatedFiles.map(\.id), ["f_2"])
    XCTAssertEqual(model.generatedFilesNotice, Vocabulary.chatGeneratedFilesUnavailable)
  }

  /// Spec 3.9: "Always in sync" is shown only after a successful refresh.
  func testTrustLineIsGatedOnTheLastRefresh() async {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.sessionsError = AgnesCLIError.invalidJSON("nope")
    await model.refreshConversations()
    XCTAssertFalse(model.lastRefreshSucceeded)

    cli.sessionsError = nil
    await model.refreshConversations()
    XCTAssertTrue(model.lastRefreshSucceeded)
  }
}

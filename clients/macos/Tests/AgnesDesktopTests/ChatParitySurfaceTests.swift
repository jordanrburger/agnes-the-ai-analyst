import Foundation
import XCTest

@testable import AgnesCore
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
      if case .send(_, let input, _) = command { return input } else { return nil }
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
  /// The real `chat sessions files` wire (`app/api/chat_session_files.py`'s
  /// `SessionFileEntry`) has no `group` field at all — every file decodes to
  /// the `.uploaded` default, and `generatedFiles` is empty. This replaces
  /// the old fixture-invented "splits uploaded from generated" scenario,
  /// which no server response could ever produce.
  func testFilesDrawerListsEveryFileUnderUploadedWhenTheServerSendsNoGroup() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.filesResult = .success(
      try AgnesCLIOutputParser.parseConversationFiles(
        CLIFixture.text("handauthored_session_files")))

    await model.refreshFiles(executable: executable)

    XCTAssertEqual(
      model.uploadedFiles.map(\.id), ["workspace/orders.csv", "workspace/revenue.png"])
    XCTAssertEqual(model.generatedFiles, [])
    XCTAssertEqual(model.generatedFilesNotice, Vocabulary.chatGeneratedFilesUnavailable)
  }

  /// `SessionFilesResponse.truncated` used to be silently dropped by
  /// `ConversationFileEnvelope` — a truncated listing read as complete.
  func testFilesDrawerSurfacesATruncatedListing() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.filesResult = .success(
      try AgnesCLIOutputParser.parseConversationFiles(
        CLIFixture.text("handauthored_session_files")))
    cli.filesTruncated = true

    await model.refreshFiles(executable: executable)

    XCTAssertTrue(model.sessionFilesTruncated)
  }

  /// `download(file:to: executable:)` had no test at all — not the
  /// argument shape, not the `filesError` path.
  func testDownloadPassesTheConversationAndFileIDAndDestinationThrough() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    let destination = URL(fileURLWithPath: "/tmp/orders.csv")
    let conversationFile = try AgnesCLIOutputParser.decode(
      ConversationFile.self, from: #"{"path": "workspace/orders.csv", "name": "orders.csv"}"#)
    // A download is only ever of a row the drawer listed for the open
    // conversation.
    cli.filesResult = .success([conversationFile])
    await model.refreshFiles(executable: executable)

    await model.download(file: conversationFile, to: destination, executable: executable)

    XCTAssertEqual(cli.downloadCalls.count, 1)
    XCTAssertEqual(cli.downloadCalls.first?.conversationID, "s1")
    XCTAssertEqual(cli.downloadCalls.first?.fileID, "workspace/orders.csv")
    XCTAssertEqual(cli.downloadCalls.first?.destination, destination)
    XCTAssertNil(model.filesError)
  }

  /// A failed download surfaces the error rather than being swallowed.
  func testDownloadFailurePopulatesFilesError() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.downloadConversationFileError = AgnesCLIError.commandFailed(
      exitCode: 1, standardError: "disk full")
    let conversationFile = try AgnesCLIOutputParser.decode(
      ConversationFile.self, from: #"{"path": "workspace/orders.csv", "name": "orders.csv"}"#)
    cli.filesResult = .success([conversationFile])
    await model.refreshFiles(executable: executable)

    await model.download(
      file: conversationFile, to: URL(fileURLWithPath: "/tmp/orders.csv"), executable: executable)

    XCTAssertNotNil(model.filesError)
  }

  /// `refreshFiles`'s failure path: a `command_unavailable` typed error maps
  /// to the shared "update the CLI" message rather than its raw text.
  func testRefreshFilesMapsCommandUnavailableToTheUpdateCLIMessage() async {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.filesResult = .failure(
      AgnesCLIError.typed(code: "command_unavailable", message: "no such command"))

    await model.refreshFiles(executable: executable)

    XCTAssertEqual(model.filesError, Vocabulary.desktopUpdateCLI)
  }

  /// `copyTranscript`'s failure path returns `nil` and surfaces the error;
  /// the re-entrancy guard refuses a second call while one is already
  /// running.
  func testCopyTranscriptFailurePathAndReentrancyGuard() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.transcriptMarkdownResult = .failure(AgnesCLIError.invalidJSON("boom"))

    let result = await model.copyTranscript(executable: executable)

    XCTAssertNil(result)
    XCTAssertNotNil(model.filesError)
    XCTAssertFalse(model.isCopyingTranscript, "the guard must clear even on failure")
  }

  /// `clearLiveState` (run on disconnect) drops `capabilities` and
  /// `sessionFiles` — a surface gated on a capability, or a file listing,
  /// must never stay unlocked/populated after the process that reported it
  /// is gone.
  func testDisconnectClearsCapabilitiesAndSessionFiles() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit", "artifacts"])
    cli.filesResult = .success(
      try AgnesCLIOutputParser.parseConversationFiles(
        CLIFixture.text("handauthored_session_files")))
    await model.refreshFiles(executable: executable)
    XCTAssertFalse(model.sessionFiles.isEmpty)
    XCTAssertTrue(model.supports(.artifacts))

    _ = await model.disconnect(cancelRunningTurn: false)

    XCTAssertTrue(model.sessionFiles.isEmpty)
    XCTAssertFalse(model.supports(.artifacts))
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

  /// A workspace change must drop a previous workspace's "the trust line
  /// may claim sync" flag, not let it survive until the next refresh
  /// against the new workspace actually runs.
  func testInvalidateTrustClearsTheRefreshFlag() async {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    await model.refreshConversations()
    XCTAssertTrue(model.lastRefreshSucceeded)

    model.invalidateTrust()
    XCTAssertFalse(model.lastRefreshSucceeded)
  }

  private func agentCardJSON(id: String, slug: String, name: String, ownershipKind: String, role: String? = nil)
    -> String
  {
    let roleField = role.map { "\"role\": \"\($0)\"," } ?? ""
    return """
      {"data": [
        {"id": "\(id)", "slug": "\(slug)", "name": "\(name)", "status": "ready",
         \(roleField)
         "counts": {"knowledge": 0, "tools": 0, "surfaces": 0},
         "ownership": {"kind": "\(ownershipKind)"},
         "management": {"edit": {"available": false}, "delete": {"available": false}}}
      ]}
      """
  }

  /// A "Suggested for you" chip clicked with no conversation open opens a
  /// new one with the account's default agent and sends the prompt as the
  /// first message once connected — never stranding the prompt in a draft
  /// that outlives a failed launch.
  func testSuggestionChipOpensAConversationWithTheDefaultAgentAndSendsThePrompt() async throws {
    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(id: "a1", slug: "bot", name: "Bot", ownershipKind: "default")))
    await model.refreshAgentCards()
    XCTAssertEqual(model.defaultAgentSlug, "bot")
    XCTAssertNil(model.suggestionChipBlockedReason)
    XCTAssertNil(model.selectedConversationID, "no conversation exists yet")

    async let started: Void = model.sendSuggestionFromEmptyState("Show revenue")
    await runner.waitUntilStarted()
    runner.emitLine(hello(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"]))
    runner.emitLine(session)
    await started

    XCTAssertEqual(model.selectedConversationID, "s1")
    let sends = runner.sentCommands().compactMap { command -> String? in
      if case .send(_, let input, _) = command { return input } else { return nil }
    }
    XCTAssertEqual(sends, ["Show revenue"])
  }

  func testASuggestionClickedBeforeTheAgentCardsLoadWaitsForThemAndOpensTheDefaultAgent()
    async throws
  {
    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(id: "a1", slug: "bot", name: "Bot", ownershipKind: "default")))
    cli.blockNextAgentCards()
    let loading = Task { await model.refreshAgentCards() }
    await cli.waitUntilAgentCardsIsBlocked()
    XCTAssertNil(model.suggestionChipBlockedReason)

    async let started: Void = model.sendSuggestionFromEmptyState("Show revenue")
    for _ in 0..<20 { await Task.yield() }
    XCTAssertEqual(runner.startCount, 0)

    cli.resumeAgentCards()
    await runner.waitUntilStarted()
    runner.emitLine(hello(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"]))
    runner.emitLine(session)
    await started
    await loading.value

    XCTAssertEqual(cli.agentCardsCallCount, 1)
    XCTAssertEqual(model.selectedConversationID, "s1")
    let sends = runner.sentCommands().compactMap { command -> String? in
      if case .send(_, let input, _) = command { return input } else { return nil }
    }
    XCTAssertEqual(sends, ["Show revenue"])
  }

  func testAFirstMessageWaitingForAgentCardsIsNotSentIntoAConversationOpenedMeanwhile()
    async throws
  {
    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(id: "a1", slug: "bot", name: "Bot", ownershipKind: "default")))
    await model.beginNewConversation()
    model.setDraft("hello")
    cli.blockNextAgentCards()

    async let sent: Void = model.send()
    await cli.waitUntilAgentCardsIsBlocked()
    async let switched: Void = model.select(conversationID: "s1")
    await runner.waitUntilStarted()
    runner.emitLine(hello(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"]))
    runner.emitLine(session)
    await switched
    cli.resumeAgentCards()
    await sent

    XCTAssertEqual(runner.startCount, 1, "only the selected conversation started")
    let sends = runner.sentCommands().compactMap { command -> String? in
      if case .send(_, let input, _) = command { return input } else { return nil }
    }
    XCTAssertEqual(sends, [], "the waiting first message must not land in the other conversation")
    XCTAssertEqual(model.selectedConversationID, "s1")
  }

  /// New chat lands on the empty state with no connection; typing a first
  /// message and pressing Send must open the default agent and send that
  /// text as the conversation's first message, exactly like a suggestion
  /// chip.
  func testNewChatThenTypedFirstMessageOpensTheDefaultAgentAndSendsIt() async throws {
    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(id: "a1", slug: "bot", name: "Bot", ownershipKind: "default")))
    await model.refreshAgentCards()
    await model.beginNewConversation()
    XCTAssertNil(model.selectedConversationID)

    model.setDraft("How did revenue do?")
    XCTAssertTrue(model.canSend, model.sendBlockedReason ?? "")
    XCTAssertNil(model.sendBlockedReason)

    async let sent: Void = model.send()
    // Bounded, unlike `waitUntilStarted()`: a Send that never launches must
    // fail this test, not hang it.
    await runner.waitUntilStartCount(atLeast: 1)
    guard runner.startCount == 1 else {
      await sent
      return XCTFail("Send must open the default agent")
    }
    await runner.waitUntilStarted()
    runner.emitLine(hello(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"]))
    runner.emitLine(session)
    await sent

    XCTAssertEqual(model.selectedConversationID, "s1")
    let sends = runner.sentCommands().compactMap { command -> String? in
      if case .send(_, let input, _) = command { return input } else { return nil }
    }
    XCTAssertEqual(sends, ["How did revenue do?"])
    XCTAssertEqual(model.currentState.draft, "")
  }

  /// A first message whose conversation cannot start stays in the empty
  /// state's composer, with the launch error shown, so Send can retry it —
  /// never moved into a placeholder conversation that has no connection.
  func testAFailedLaunchKeepsTheTypedFirstMessageInTheEmptyState() async throws {
    let failing = FakeChatSessionRunner(startError: .launchFailed("No such file"))
    let chat = ChatModel(
      runnerFactory: { failing }, cli: cli,
      executableLocator: { .success(URL(fileURLWithPath: "/tmp/agnes")) })
    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(id: "a1", slug: "bot", name: "Bot", ownershipKind: "default")))
    await chat.refreshAgentCards()
    await chat.beginNewConversation()
    chat.setDraft("Summarize sales")

    await chat.send()

    XCTAssertEqual(failing.startCount, 1)
    XCTAssertNil(chat.selectedConversationID, "back on the empty state, not a dead placeholder")
    XCTAssertEqual(chat.currentState.draft, "Summarize sales")
    XCTAssertNotNil(chat.connectionError, "the launch failure is shown")
    XCTAssertTrue(chat.canSend, "Send can retry")
    XCTAssertFalse(chat.states.keys.contains { $0.hasPrefix("new:") })
  }

  /// Without a default agent the typed first message cannot be sent, and
  /// Send says why rather than being a dead control.
  func testATypedFirstMessageWaitsForADefaultAgent() async {
    await model.refreshAgentCards()
    await model.beginNewConversation()
    model.setDraft("hello")
    XCTAssertFalse(model.canSend)
    XCTAssertEqual(model.sendBlockedReason, ChatGateReason.noDefaultAgent)
    await model.send()
    XCTAssertEqual(runner.startCount, 0)
    XCTAssertEqual(model.currentState.draft, "hello", "the typed text is kept")
  }

  /// With no default agent known yet the chip is a named, disabled no-op —
  /// it must never write a draft or start a child.
  func testSuggestionChipIsBlockedUntilADefaultAgentIsKnown() async {
    XCTAssertNil(model.suggestionChipBlockedReason)
    await model.refreshAgentCards()
    XCTAssertEqual(model.suggestionChipBlockedReason, ChatGateReason.noDefaultAgent)

    await model.sendSuggestionFromEmptyState("Show revenue")

    XCTAssertNil(model.selectedConversationID)
    XCTAssertEqual(runner.startCount, 0)
    XCTAssertEqual(model.currentState.draft, "")
  }

  /// The agent-scoped intro replaces the empty transcript for a freshly
  /// opened, named, non-default agent, and is withdrawn once that same
  /// agent turns out to be the account's default.
  func testAgentScopedIntroForANamedAgentButNotForTheDefault() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(
          id: "a1", slug: "bot", name: "Bot Agent", ownershipKind: "mine",
          role: "Helps with bot things.")))
    await model.refreshAgentCards()

    let card = try XCTUnwrap(model.agentScopedIntroAgent)
    XCTAssertEqual(card.name, "Bot Agent")

    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(id: "a1", slug: "bot", name: "Bot Agent", ownershipKind: "default")))
    await model.refreshAgentCards()
    XCTAssertNil(model.agentScopedIntroAgent, "the account's default agent never gets the intro")
  }

  /// The intro must also render for a RESUMED conversation that has no
  /// messages yet — gated on the session's own agent, never on whether this
  /// desktop just opened the conversation fresh.
  func testAgentScopedIntroAlsoRendersForAResumedEmptyAgentScopedConversation() async throws {
    model.conversations = [ConversationRow(id: "s1", agentID: "a1")]
    async let selected: Void = model.select(conversationID: "s1")
    await runner.waitUntilStarted()
    runner.emitLine(hello(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"]))
    runner.emitLine(
      """
      {"type":"SESSION","op_id":null,"session_id":"s1","agent_id":"a1","agent_slug":"bot",\
      "state":"active","resumed":true,"messages":[],"history_truncated":false}
      """)
    await selected

    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(
          id: "a1", slug: "bot", name: "Bot Agent", ownershipKind: "mine",
          role: "Helps with bot things.")))
    await model.refreshAgentCards()

    let card = try XCTUnwrap(model.agentScopedIntroAgent)
    XCTAssertEqual(card.name, "Bot Agent")
  }

  /// A draft the user had already started typing must survive an "Ask
  /// again" click, not be silently replaced by the resent text.
  func testAskAgainRestoresANonEmptyDraftAfterResending() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    model.setDraft("what is revenue")
    await model.send()
    await waitUntil { self.model.turn.isActive }
    runner.emitLine(
      """
      {"type":"TURN_END","op_id":"\(try XCTUnwrap(model.turn.opID))","outcome":"finished",\
      "request_state":"done","remote_state":"stopped","stream_complete":true,"dropped_records":0,\
      "error":null}
      """)
    await waitUntil { !self.model.turn.isActive }

    model.setDraft("a different question, still being typed")
    await model.askAgain()
    await waitUntil { self.model.turn.isActive }

    XCTAssertEqual(model.currentState.draft, "a different question, still being typed")
  }

  /// Spec §5 requires an unknown enum value be rendered as its `label`,
  /// never dropped — a file in a `group` this build does not recognise must
  /// still be listed.
  func testFilesDrawerKeepsAFileWithAnUnknownGroup() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    let json = """
      {"files": [
        {"path": "f_1", "name": "orders.csv", "group": "uploaded", "size_bytes": 1},
        {"path": "f_3", "name": "weird.bin", "group": "archived", "size_bytes": 2}
      ]}
      """
    cli.filesResult = .success(try AgnesCLIOutputParser.parseConversationFiles(json))

    await model.refreshFiles(executable: executable)

    XCTAssertEqual(model.otherFiles.map(\.id), ["f_3"])
    XCTAssertEqual(model.otherFiles.first?.groupLabel, "archived")
  }

  /// Before `agentCards` has loaded or matched, the selector falls back to
  /// the plain `AgentRow` name it already has — never the brand default
  /// for a genuinely named agent — and only shows the brand name once a
  /// card confirms the agent really is the default.
  func testAgentSelectorLabelNeverBrandNamesAKnownAgent() async throws {
    await connect(capabilities: ["send", "cancel", "upload", "history", "delete", "exit"])
    cli.agents = [AgentRow(id: "a1", slug: "bot", name: "Bot Named")]
    await model.refreshAgents()
    XCTAssertEqual(
      model.currentAgentSelectorLabel, "Bot Named",
      "before cards load, fall back to the AgentRow name")

    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(id: "a1", slug: "bot", name: "Bot Named", ownershipKind: "mine")))
    await model.refreshAgentCards()
    XCTAssertEqual(model.currentAgentSelectorLabel, "Bot Named")

    cli.agentCardsResult = .success(
      try AgnesCLIOutputParser.parseAgentCards(
        agentCardJSON(id: "a1", slug: "bot", name: "Bot Named", ownershipKind: "default")))
    await model.refreshAgentCards()
    XCTAssertEqual(model.currentAgentSelectorLabel, Vocabulary.brandDefaultName)
  }
}

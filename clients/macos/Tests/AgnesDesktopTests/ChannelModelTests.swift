import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

private struct ParkedScheduler: RefreshScheduling {
  func sleep(_ seconds: TimeInterval) async {
    try? await Task.sleep(nanoseconds: 3_600_000_000_000)
  }
}

final class ChannelTestCLI: AgnesCLIProviding, @unchecked Sendable {
  private let lock = NSLock()
  private var _available = true
  private var _showError: AgnesCLIError?
  private var _threadsError: AgnesCLIError?
  private var _postError: Error?
  private var _postDelay: UInt64 = 0
  private var _threads: [ChannelThread] = []
  private var _pages: [ChannelMessagePage] = []
  private var _postResult = ChannelPostResult(message: nil, turn: nil)
  private var _turnResults: [Result<ChannelTurn, AgnesCLIError>] = []
  private var _posts: [(text: String, ask: Bool, viaFile: Bool)] = []
  private var _helpText = ""
  private var _messagesDelay: UInt64 = 0
  private var _messageCalls = 0
  private var _reads: [Int] = []
  private var _railCalls = 0
  private var _railRows = [ChannelRailRow(id: "ch_1", name: "Costs", agentID: "a1", agentName: "Channel tester")]
  private var _messagesErrors: [AgnesCLIError] = []
  private var _railError: AgnesCLIError?
  private var _members: [ChannelMember] = []
  private var _membersError: AgnesCLIError?
  private var _membersHang = false

  private func locked<T>(_ body: () -> T) -> T { lock.withLock(body) }

  var available: Bool {
    get { locked { _available } }
    set { locked { _available = newValue } }
  }
  var showError: AgnesCLIError? {
    get { locked { _showError } }
    set { locked { _showError = newValue } }
  }
  var threadsError: AgnesCLIError? {
    get { locked { _threadsError } }
    set { locked { _threadsError = newValue } }
  }
  var postError: Error? {
    get { locked { _postError } }
    set { locked { _postError = newValue } }
  }
  var postDelay: UInt64 {
    get { locked { _postDelay } }
    set { locked { _postDelay = newValue } }
  }
  var threads: [ChannelThread] {
    get { locked { _threads } }
    set { locked { _threads = newValue } }
  }
  var pages: [ChannelMessagePage] {
    get { locked { _pages } }
    set { locked { _pages = newValue } }
  }
  var postResult: ChannelPostResult {
    get { locked { _postResult } }
    set { locked { _postResult = newValue } }
  }
  var turnResults: [Result<ChannelTurn, AgnesCLIError>] {
    get { locked { _turnResults } }
    set { locked { _turnResults = newValue } }
  }
  var posts: [(text: String, ask: Bool, viaFile: Bool)] { locked { _posts } }
  var messageCalls: Int { locked { _messageCalls } }
  var helpText: String {
    get { locked { _helpText } }
    set { locked { _helpText = newValue } }
  }
  var messagesDelay: UInt64 {
    get { locked { _messagesDelay } }
    set { locked { _messagesDelay = newValue } }
  }
  var reads: [Int] { locked { _reads } }
  var railCalls: Int { locked { _railCalls } }
  var railRows: [ChannelRailRow] {
    get { locked { _railRows } }
    set { locked { _railRows = newValue } }
  }
  var messagesErrors: [AgnesCLIError] {
    get { locked { _messagesErrors } }
    set { locked { _messagesErrors = newValue } }
  }
  var railError: AgnesCLIError? {
    get { locked { _railError } }
    set { locked { _railError = newValue } }
  }
  var members: [ChannelMember] {
    get { locked { _members } }
    set { locked { _members = newValue } }
  }
  var membersHang: Bool {
    get { locked { _membersHang } }
    set { locked { _membersHang = newValue } }
  }
  var membersError: AgnesCLIError? {
    get { locked { _membersError } }
    set { locked { _membersError = newValue } }
  }

  func version(executable: URL) async throws -> String { "agnes, version 1.6.0" }
  func agentUsage(executable: URL, agentSlug: String) async throws -> AgentUsage {
    throw AgnesCLIError.invalidJSON("not used")
  }
  func runAgent(executable: URL, requestID: UUID, agentSlug: String, prompt: String) async throws
    -> AgentRunResult
  { throw AgnesCLIError.invalidJSON("not used") }
  func cancel(requestID: UUID) {}
  func cancelAll() {}
  func listChatSessions(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> [ConversationRow] { [] }
  func listChatSessionsPage(
    executable: URL, scope: ChatSessionScope, limit: Int?, cursor: String?
  ) async throws -> ConversationPage { ConversationPage(rows: [], nextCursor: nil) }
  func listAgents(executable: URL) async throws -> [AgentRow] { [] }
  func commandAvailable(executable: URL, path: [String]) async throws -> Bool { available }
  func commandHelpText(executable: URL, path: [String]) async throws -> String { helpText }
  func notifications(executable: URL, section: InboxSection, before: String?, limit: Int)
    async throws -> NotificationPage
  { NotificationPage(items: [], nextCursor: nil) }
  func agentConversations(executable: URL) async throws -> [AgentConversationRow] { [] }

  func channelRail(executable: URL) async throws -> [ChannelRailRow] {
    let (rows, error) = locked { () -> ([ChannelRailRow], AgnesCLIError?) in
      _railCalls += 1
      return (_railRows, _railError)
    }
    if let error { throw error }
    return rows
  }
  func channelMembers(executable: URL, channelID: String) async throws -> [ChannelMember] {
    if membersHang { try await Task.sleep(for: .seconds(3600)) }
    if let error = membersError { throw error }
    return members
  }
  func channelShow(executable: URL, channelID: String) async throws -> ChannelDetail {
    if let error = showError { throw error }
    return ChannelDetail(
      id: channelID, name: "Costs", agentSlug: "channel-tester", agentName: "Channel tester",
      role: "member", status: "open", viewerUserID: "me", canAskAgent: true)
  }
  func channelThreads(executable: URL, channelID: String, includeClosed: Bool) async throws
    -> [ChannelThread]
  {
    if let error = threadsError { throw error }
    return threads
  }
  func channelMessages(executable: URL, threadID: String, afterSeq: Int, limit: Int) async throws
    -> ChannelMessagePage
  {
    let delay = locked { () -> UInt64 in
      _messageCalls += 1
      return _messagesDelay
    }
    if delay > 0 { try? await Task.sleep(nanoseconds: delay) }
    let failure = locked { _messagesErrors.isEmpty ? nil : _messagesErrors.removeFirst() }
    if let failure { throw failure }
    return locked {
      guard !_pages.isEmpty else { return ChannelMessagePage(messages: []) }
      return _pages.count > 1 ? _pages.removeFirst() : _pages[0]
    }
  }
  func postChannelMessage(
    executable: URL, threadID: String, text: String, ask: Bool, viaFile: Bool
  ) async throws
    -> ChannelPostResult
  {
    let delay = postDelay
    if delay > 0 { try? await Task.sleep(nanoseconds: delay) }
    let (result, error) = locked { () -> (ChannelPostResult, Error?) in
      _posts.append((text, ask, viaFile))
      return (_postResult, _postError)
    }
    if let error { throw error }
    return result
  }
  func markChannelThreadRead(executable: URL, threadID: String, seq: Int) async throws
    -> ChannelReadResult
  {
    locked { _reads.append(seq) }
    return ChannelReadResult(readSeq: seq, unread: 0)
  }
  func channelTurn(executable: URL, turnID: String, stop: Bool) async throws -> ChannelTurn {
    let next: Result<ChannelTurn, AgnesCLIError> = locked {
      guard !_turnResults.isEmpty else {
        return .success(ChannelTurn(id: turnID, status: .running))
      }
      return _turnResults.count > 1 ? _turnResults.removeFirst() : _turnResults[0]
    }
    return try next.get()
  }
}

@MainActor
final class ChannelModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  private func message(_ seq: Int, kind: ChannelAuthorKind = .person, turnID: String? = nil)
    -> ChannelMessage
  {
    ChannelMessage(
      seq: seq, authorKind: kind, authorUserID: kind == .person ? "u2" : nil, authorName: "Ana",
      body: "m\(seq)", turnID: turnID)
  }

  private func openedModel(_ cli: ChannelTestCLI) async -> ChannelModel {
    cli.threads = [ChannelThread(id: "th_1", title: "AWS vs GCP", messageCount: 3)]
    let model = ChannelModel(cli: cli, scheduler: ParkedScheduler())
    await model.open(channelID: "ch_1", executable: executable)
    return model
  }

  private func waitUntil(_ condition: @escaping @MainActor () -> Bool) async {
    let deadline = Date().addingTimeInterval(2)
    while !condition(), Date() < deadline {
      try? await Task.sleep(nanoseconds: 2_000_000)
    }
  }

  func testOpeningAChannelShowsItsFirstTopicAndPollingDedupesBySeq() async {
    let cli = ChannelTestCLI()
    cli.pages = [
      ChannelMessagePage(messages: [message(1), message(2), message(3)], lastSeq: 3),
      ChannelMessagePage(messages: [message(2), message(3), message(4)], lastSeq: 4),
    ]
    let model = await openedModel(cli)
    XCTAssertEqual(model.threadID, "th_1")
    XCTAssertEqual(model.messages.map(\.seq), [1, 2, 3])

    await model.poll()
    XCTAssertEqual(model.messages.map(\.seq), [1, 2, 3, 4])
    XCTAssertEqual(ChannelModel.merged([message(2)], [message(1), message(2)]).map(\.seq), [1, 2])
  }

  func testALockingRefusalShowsItsReasonInsteadOfTopics() async {
    let cli = ChannelTestCLI()
    cli.showError = .typed(code: "not_a_member", message: "not_a_member")
    let model = await openedModel(cli)
    XCTAssertEqual(model.lockedReason, Vocabulary.channelsReasonNotAMember)
    XCTAssertTrue(model.openThreads.isEmpty)
    XCTAssertNil(model.threadID)
  }

  func testDeactivatingTheAppKeepsTheTranscriptWhileLeavingTheChannelPurgesIt() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1), message(2)], lastSeq: 2)]
    cli.members = [ChannelMember(userID: "u2", email: "ana@example.com", name: "Ana")]
    let model = await openedModel(cli)
    model.setVisible(true)
    await waitUntil { !model.members.isEmpty }

    model.setAppActive(false)
    XCTAssertFalse(model.isPollLoopRunning)
    XCTAssertEqual(model.messages.map(\.seq), [1, 2])
    XCTAssertNotNil(model.channel)
    XCTAssertEqual(model.openThreads.map(\.id), ["th_1"])

    model.setAppActive(true)
    XCTAssertTrue(model.isPollLoopRunning)
    XCTAssertEqual(model.messages.map(\.seq), [1, 2])
    XCTAssertEqual(model.threadID, "th_1")

    model.setVisible(false)
    XCTAssertTrue(model.messages.isEmpty)
    XCTAssertNil(model.channel)
    XCTAssertTrue(model.openThreads.isEmpty)
    XCTAssertTrue(model.members.isEmpty)
  }

  func testARefreshReplacesTheMembersAndAFailedOneKeepsThem() async {
    let cli = ChannelTestCLI()
    cli.members = [ChannelMember(userID: "u2", email: "ana@example.com", name: "Ana")]
    let model = await openedModel(cli)
    await waitUntil { !model.members.isEmpty }

    cli.members = [ChannelMember(userID: "u3", email: "jan@example.com", name: "Jan")]
    await model.refreshListing()
    await waitUntil { model.members.map(\.userID) == ["u3"] }

    cli.membersError = .commandFailed(exitCode: 1, standardError: "unreachable")
    await model.refreshListing()
    XCTAssertEqual(model.members.map(\.userID), ["u3"])
  }

  func testASlowMemberLookupNeverHoldsUpTheChannelRefresh() async {
    let cli = ChannelTestCLI()
    let model = await openedModel(cli)
    cli.membersHang = true
    cli.threads = [ChannelThread(id: "th_9", title: "Fresh topic", messageCount: 1)]
    await model.refreshListing()
    XCTAssertEqual(model.openThreads.map(\.id), ["th_9"])
  }

  func testRailSectionsKeepTheirPlaceUntilASuccessfulLoadProvesThemEmpty() async {
    XCTAssertEqual(RailLayout.sections(for: nil, accountPending: true), [.agents, .channels, .chats])
    let cli = ChannelTestCLI()
    let channels = ChannelsModel(cli: cli, probe: CLIFeatureProbe())
    XCTAssertEqual(channels.railPhase, .loading)

    cli.railError = .commandFailed(exitCode: 1, standardError: "unreachable")
    await channels.refresh(executable: executable, respectingBackoff: false, capability: .on)
    XCTAssertEqual(channels.railPhase, .failed, "a failed load is shown, never hidden")

    cli.railError = nil
    cli.railRows = []
    await channels.refresh(executable: executable, respectingBackoff: false, capability: .on)
    XCTAssertEqual(channels.railPhase, .hidden)

    cli.railRows = [ChannelRailRow(id: "ch_2", name: "Ops", agentID: "a1", agentName: "Ops bot")]
    await channels.refresh(executable: executable, respectingBackoff: false, capability: .on)
    XCTAssertEqual(channels.railPhase, .rows)

    await channels.refresh(executable: executable, respectingBackoff: false, capability: .off)
    XCTAssertEqual(channels.railPhase, .hidden)
  }

  func testMentionMenuFoldsCaseAndDiacriticsAndOffersTheServerHandle() {
    let channel = ChannelDetail(
      id: "ch_1", name: "Costs", agentSlug: "cost-bot", agentName: "Cost Bot", viewerUserID: "me",
      canAskAgent: true)
    let options = ChannelMention.options(
      channel: channel,
      members: [
        ChannelMember(userID: "me", email: "me@example.com", name: "Me Myself"),
        ChannelMember(userID: "u1", email: "Ana.Novakova@example.com", name: "Ana Nováková"),
        ChannelMember(userID: "u2", email: "jan@example.com", name: "Jan Dvořák"),
        ChannelMember(userID: "u3", email: "jan@other.example", name: "Jan Černý"),
        ChannelMember(userID: "u4", email: "cost-bot@example.com", name: "Cost Person"),
        ChannelMember(userID: "u5", email: nil, name: "No Email"),
      ])
    let cases: [(text: String, tokens: [String]?)] = [
      ("@", ["@cost-bot", "@ana.novakova", "@jan@example.com", "@jan@other.example", "@cost-bot@example.com"]),
      ("Hi @NOVÁK", ["@ana.novakova"]),
      ("@dvorak", ["@jan@example.com"]),
      ("@cerny", ["@jan@other.example"]),
      ("@cost", ["@cost-bot", "@cost-bot@example.com"]),
      ("@ana nov", nil),
      ("Ask (@cost-bo", ["@cost-bot", "@cost-bot@example.com"]),
      ("a.@cost", nil),
      ("x@@cost", nil),
      ("@zzz", []),
      ("@me", []),
      ("mail@ana", nil),
      ("first line\n@jan", ["@jan@example.com", "@jan@other.example"]),
    ]
    func caret(_ offset: Int) -> NSRange { NSRange(location: offset, length: 0) }
    for (text, tokens) in cases {
      XCTAssertEqual(
        ChannelMention.menuItems(options, text: text, selection: caret(text.utf16.count))?.map(\.token),
        tokens, text)
    }
    XCTAssertEqual(options.map(\.kind), [.agent, .person, .person, .person, .person])
    let atEnd = ChannelMention.inserting(options[1], into: "Hi @nov", selection: caret(7))
    XCTAssertEqual(atEnd?.text, "Hi @ana.novakova ")
    XCTAssertEqual(atEnd?.selection, caret(17))

    let before = "@an please check this"
    XCTAssertEqual(ChannelMention.context(in: before, selection: caret(3))?.query, "an")
    let kept = ChannelMention.inserting(options[1], into: before, selection: caret(3))
    XCTAssertEqual(kept?.text, "@ana.novakova please check this")
    XCTAssertEqual(kept?.selection, caret(14))

    let middle = "Please ask @cos about April"
    let agent = ChannelMention.inserting(options[0], into: middle, selection: caret(15))
    XCTAssertEqual(agent?.text, "Please ask @cost-bot about April")
    XCTAssertEqual(agent?.selection, caret(21))

    XCTAssertNil(ChannelMention.menuItems(options, text: "Hi @jan", selection: caret(0)))
    XCTAssertNil(ChannelMention.menuItems(options, text: "Hi @jan", selection: caret(2)))
    XCTAssertNil(ChannelMention.menuItems(options, text: "Hi @jan", selection: NSRange(location: 4, length: 3)))
    XCTAssertNotNil(ChannelMention.menuItems(options, text: "Hi @jan", selection: caret(7)))
    var paused = channel
    paused.canAskAgent = false
    XCTAssertEqual(ChannelMention.options(channel: paused, members: []).first?.isDisabled, true)
  }

  func testAnOlderCLIWithoutChannelCommandsHidesTheSectionWithoutCallingIt() async {
    let cli = ChannelTestCLI()
    cli.available = false
    let channels = ChannelsModel(cli: cli, probe: CLIFeatureProbe())
    await channels.refresh(executable: executable, respectingBackoff: false, capability: .on)
    XCTAssertFalse(channels.isVisible)
    XCTAssertNil(channels.errorMessage)
    XCTAssertEqual(cli.railCalls, 0)

    cli.available = true
    let fresh = ChannelsModel(cli: cli, probe: CLIFeatureProbe())
    await fresh.refresh(executable: executable, respectingBackoff: false, capability: .on)
    XCTAssertTrue(fresh.isVisible)
    XCTAssertEqual(fresh.rows.map(\.id), ["ch_1"])
  }

  func testReadAckNeverPassesTheNewestDisplayedMessage() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1), message(2), message(3)], lastSeq: 3)]
    let model = await openedModel(cli)
    model.setVisible(true)
    model.reportNewestVisible(seq: 99)
    XCTAssertTrue(cli.reads.isEmpty, "no acknowledgement while the window is not key")

    model.setWindowKey(true)
    await waitUntil { !cli.reads.isEmpty }
    XCTAssertEqual(cli.reads, [3])
    model.setVisible(false)

    XCTAssertNil(ChannelReadAck.target(displayedSeqs: [5, 6], readSeq: 0, seenThrough: 6))
    XCTAssertEqual(ChannelReadAck.target(displayedSeqs: [1, 2, 4], readSeq: 0, seenThrough: 4), 2)
    XCTAssertEqual(ChannelReadAck.target(displayedSeqs: [1, 2, 3], readSeq: 0, seenThrough: 2), 2)
    XCTAssertNil(ChannelReadAck.target(displayedSeqs: [1, 2], readSeq: 2, seenThrough: 2))
  }

  func testTheAgentIsAskedOnlyWhenTheUserChoosesTo() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = await openedModel(cli)

    for (text, toggle) in [
      ("Plain discussion", false), ("@channel-tester totals?", false), ("Totals?", true),
      ("write to mail@channel-tester.com", false), ("@channel-testers hi", false),
    ] {
      model.draft = text
      model.askAgent = toggle
      await model.send()
    }
    XCTAssertEqual(cli.posts.map(\.ask), [false, true, true, false, false])
  }

  func testATrackedTurnEndsInAnOutcomeInsteadOfSpinningForever() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    cli.postResult = ChannelPostResult(
      message: message(2), turn: ChannelTurn(id: "turn_1", status: .running, actorUserID: "me"))
    cli.turnResults = [.success(ChannelTurn(id: "turn_1", status: .failed, refusalCode: "lease_expired"))]
    let model = await openedModel(cli)
    model.draft = "@channel-tester totals?"
    await model.send()
    XCTAssertNotNil(model.workingText)

    await model.poll()
    XCTAssertNil(model.runningTurn)
    XCTAssertFalse(model.isTrackingTurn)
    XCTAssertEqual(model.visibleOutcome, .failed(turnID: "turn_1", code: "lease_expired"))

    cli.turnResults = [.failure(.commandFailed(exitCode: 1, standardError: "boom"))]
    model.draft = "@channel-tester again?"
    cli.postResult = ChannelPostResult(
      message: message(3), turn: ChannelTurn(id: "turn_2", status: .running, actorUserID: "me"))
    await model.send()
    for _ in 0..<ChannelModel.maxTurnStatusFailures { await model.poll() }
    XCTAssertFalse(model.isTrackingTurn)
    XCTAssertNil(model.runningTurn)
    XCTAssertEqual(model.visibleOutcome, .lost(turnID: "turn_2"))
  }

  func testARefusalThatStoredNothingKeepsTheDraftAndSaysItWasNotPosted() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = await openedModel(cli)
    cli.postError = AgnesCLIError.typed(code: "channel_sealed", message: "channel_sealed")
    model.draft = "@channel-tester totals?"
    await model.send()
    XCTAssertEqual(model.draft, "@channel-tester totals?")
    XCTAssertEqual(
      model.actionError, Vocabulary.channelsNotPosted(reason: Vocabulary.channelsReasonSealed))

    cli.postError = ChannelPostRefusal(code: "channel_thread_busy", stored: message(2))
    await model.send()
    XCTAssertEqual(model.draft, "")
    XCTAssertTrue(model.messages.contains { $0.seq == 2 })
    XCTAssertEqual(
      model.actionError, Vocabulary.channelsPostedBut(reason: Vocabulary.channelsReasonThreadBusy))
  }

  func testThePostRefusalSaysStoredOnlyWhenTheCLIReturnsTheStoredMessage() async {
    let runner = RecordingProcessRunner()
    runner.exitCode = 1
    runner.stdout =
      #"{"error": "channel_thread_busy", "message": {"id": "m5", "seq": 5, "author_kind": "person", "body": "hi"}}"#
    let client = AgnesCLIClient(runner: runner)
    do {
      _ = try await client.postChannelMessage(executable: executable, threadID: "th_1", text: "hi", ask: true, viaFile: false)
      XCTFail("a refused post must throw")
    } catch let refusal as ChannelPostRefusal {
      XCTAssertEqual(refusal.code, "channel_thread_busy")
      XCTAssertEqual(refusal.stored.seq, 5)
    } catch {
      XCTFail("expected a stored refusal, got \(error)")
    }

    runner.stdout = #"{"error": "channel_sealed", "message": "channel_sealed"}"#
    do {
      _ = try await client.postChannelMessage(executable: executable, threadID: "th_1", text: "hi", ask: true, viaFile: false)
      XCTFail("a refused post must throw")
    } catch let error as AgnesCLIError {
      XCTAssertEqual(error, .typed(code: "channel_sealed", message: "channel_sealed"))
    } catch {
      XCTFail("expected a typed error, got \(error)")
    }
  }

  func testEditsMadeWhileAPostIsInFlightSurviveIt() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    cli.postDelay = 50_000_000
    let model = await openedModel(cli)
    model.draft = "First line"
    let sending = Task { await model.send() }
    await waitUntil { model.isSending }
    model.draft = "First line and a follow-up"
    await sending.value
    XCTAssertEqual(cli.posts.map(\.text), ["First line"])
    XCTAssertEqual(model.draft, "and a follow-up")
    XCTAssertEqual(ChannelModel.remainingDraft(current: "Other text", submitted: "First line"), "Other text")
  }

  func testATopicClosedByAnotherMemberStaysSelectedAndReadOnly() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = await openedModel(cli)
    cli.threads = []
    await model.refreshListing()
    XCTAssertEqual(model.selectedThread?.id, "th_1")
    XCTAssertTrue(model.threadClosed)
    XCTAssertTrue(model.isReadOnly)
    XCTAssertFalse(model.messages.isEmpty)
  }

  func testAFailedTopicListShowsAnErrorUntilARetrySucceeds() async {
    let cli = ChannelTestCLI()
    cli.threadsError = .commandFailed(exitCode: 1, standardError: "boom")
    let model = ChannelModel(cli: cli, scheduler: ParkedScheduler())
    await model.open(channelID: "ch_1", executable: executable)
    XCTAssertEqual(model.listingError, Vocabulary.channelsLoadFailed)
    XCTAssertFalse(model.hasLoadedThreads)

    cli.threadsError = nil
    cli.threads = []
    await model.retryListing()
    XCTAssertNil(model.listingError)
    XCTAssertTrue(model.hasLoadedThreads)
    XCTAssertTrue(model.openThreads.isEmpty)
  }

  private func mine(_ seq: Int, _ body: String) -> ChannelMessage {
    ChannelMessage(seq: seq, authorKind: .person, authorUserID: "me", authorName: "Me", body: body)
  }

  func testALostAnswerNeverClearsTheDraftOrResends() async {
    let cli = ChannelTestCLI()
    cli.pages = [
      ChannelMessagePage(messages: [message(1)], lastSeq: 1),
      ChannelMessagePage(messages: [mine(2, "Totals?")], lastSeq: 2),
    ]
    let model = await openedModel(cli)
    cli.postError = AgnesCLIError.commandFailed(exitCode: 1, standardError: "timed out")
    model.draft = "Totals?"
    await model.send()
    XCTAssertEqual(cli.posts.count, 1)
    XCTAssertEqual(model.draft, "Totals?")
    XCTAssertTrue(model.showsPossibleDuplicate)
    model.discardDraft()
    XCTAssertEqual(model.draft, "")
    XCTAssertFalse(model.showsPossibleDuplicate)

    cli.pages = [ChannelMessagePage(messages: [], lastSeq: 2)]
    model.draft = "Second question?"
    await model.send()
    XCTAssertEqual(cli.posts.count, 2)
    XCTAssertEqual(model.draft, "Second question?")
    XCTAssertEqual(model.actionError, Vocabulary.channelsMayHavePosted)
    XCTAssertFalse(model.showsPossibleDuplicate)
  }

  func testDiscardingAPossibleDuplicateKeepsLaterEdits() async {
    let cli = ChannelTestCLI()
    cli.pages = [
      ChannelMessagePage(messages: [message(1)], lastSeq: 1),
      ChannelMessagePage(messages: [mine(2, "Totals?")], lastSeq: 2),
    ]
    let model = await openedModel(cli)
    cli.postError = AgnesCLIError.commandFailed(exitCode: 1, standardError: "timed out")
    model.draft = "Totals?"
    await model.send()
    model.draft = "Totals? And margins?"
    XCTAssertTrue(model.showsPossibleDuplicate)
    model.discardDraft()
    XCTAssertEqual(model.draft, "And margins?")
    XCTAssertFalse(model.showsPossibleDuplicate)

    cli.pages = [ChannelMessagePage(messages: [mine(3, "Again?")], lastSeq: 3)]
    model.draft = "Again?"
    await model.send()
    model.draft = "Something else"
    XCTAssertFalse(model.showsPossibleDuplicate)
    model.discardDraft()
    XCTAssertEqual(model.draft, "Something else")
  }

  func testALocalCLIRefusalIsNotSentRatherThanUncertain() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = await openedModel(cli)
    let callsBefore = cli.messageCalls
    for error: Error in [
      AgnesCLIError.typed(code: "message_file_unreadable", message: "unreadable"),
      AgnesCLIError.commandFailed(exitCode: 2, standardError: "Usage: agnes channel post"),
      CocoaError(.fileWriteUnknown),
    ] {
      cli.postError = error
      model.draft = "Totals?"
      await model.send()
      XCTAssertEqual(model.draft, "Totals?")
      XCTAssertEqual(model.actionError, Vocabulary.channelsSendFailed)
      XCTAssertFalse(model.showsPossibleDuplicate)
    }
    XCTAssertEqual(cli.messageCalls, callsBefore, "a local refusal needs no look at the topic")
  }

  func testComingBackWhileACancelledReadUnwindsStillRefreshesAtOnce() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = await openedModel(cli)
    cli.pages = [ChannelMessagePage(messages: [message(1), message(2)], lastSeq: 2)]
    cli.messagesDelay = 100_000_000
    let callsBefore = cli.messageCalls
    model.setVisible(true)
    await waitUntil { cli.messageCalls > callsBefore }
    model.setVisible(false)
    model.setVisible(true)
    await waitUntil { model.messages.count == 2 }
    XCTAssertEqual(model.messages.map(\.seq), [1, 2])
    model.setVisible(false)
  }

  func testCollapsingDoneTopicsDropsTheirCache() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = await openedModel(cli)
    cli.threads = [
      ChannelThread(id: "th_1", title: "Open", messageCount: 1),
      ChannelThread(id: "th_2", title: "Done", closedAt: "2026-10-18T10:00:00Z"),
    ]
    await model.toggleDoneThreads()
    XCTAssertEqual(model.doneThreads?.map(\.id), ["th_2"])
    await model.toggleDoneThreads()
    XCTAssertNil(model.doneThreads)

    cli.threads = [
      ChannelThread(id: "th_1", title: "Open", messageCount: 1),
      ChannelThread(id: "th_2", title: "Reopened"),
    ]
    await model.toggleDoneThreads()
    XCTAssertEqual(model.doneThreads?.map(\.id), [])
    XCTAssertEqual(model.openThreads.map(\.id), ["th_1", "th_2"])
  }

  func testAFetchStillRunningWhenTheViewLeavesPublishesNothingAndPurgesTheTranscript() async {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = await openedModel(cli)
    cli.pages = [ChannelMessagePage(messages: [message(1), message(2)], lastSeq: 2)]
    cli.messagesDelay = 100_000_000
    let callsBefore = cli.messageCalls
    model.setVisible(true)
    await waitUntil { cli.messageCalls > callsBefore }
    model.setVisible(false)
    try? await Task.sleep(nanoseconds: 250_000_000)
    XCTAssertTrue(model.messages.isEmpty)
    XCTAssertTrue(model.openThreads.isEmpty)
    XCTAssertNil(model.channel)
  }

  func testThePostTextTravelsInAPrivateFileWhenTheCLIAcceptsOne() async throws {
    let cli = ChannelTestCLI()
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    cli.helpText = "Usage: agnes channel post [OPTIONS] THREAD_ID [TEXT]\n  --file PATH"
    let model = ChannelModel(cli: cli, scheduler: ParkedScheduler(), probe: CLIFeatureProbe())
    cli.threads = [ChannelThread(id: "th_1", title: "AWS vs GCP", messageCount: 1)]
    await model.open(channelID: "ch_1", executable: executable)
    model.draft = "Board numbers"
    await model.send()
    XCTAssertEqual(cli.posts.map(\.viaFile), [true])

    for exitCode: Int32 in [0, 1] {
      let runner = RecordingProcessRunner()
      runner.exitCode = exitCode
      runner.stdout = exitCode == 0 ? #"{"message": null, "turn": null}"# : #"{"error": "boom", "message": "boom"}"#
      let client = AgnesCLIClient(runner: runner)
      _ = try? await client.postChannelMessage(
        executable: executable, threadID: "th_1", text: "Board numbers", ask: false, viaFile: true)
      let arguments = try XCTUnwrap(runner.invocations.first)
      XCTAssertFalse(arguments.contains("Board numbers"))
      let index = try XCTUnwrap(arguments.firstIndex(of: "--file"))
      XCTAssertFalse(FileManager.default.fileExists(atPath: arguments[index + 1]))
      XCTAssertEqual(Array(arguments.suffix(2)), ["--", "th_1"])
    }
  }

  private func twoTopicModel(_ cli: ChannelTestCLI) async -> ChannelModel {
    cli.threads = [
      ChannelThread(id: "th_1", title: "One", messageCount: 1),
      ChannelThread(id: "th_2", title: "Two", messageCount: 1),
    ]
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = ChannelModel(cli: cli, scheduler: ParkedScheduler())
    await model.open(channelID: "ch_1", executable: executable)
    return model
  }

  func testEachTopicKeepsItsOwnDraftAndAnInFlightSendSettlesOnItsTopic() async {
    let cli = ChannelTestCLI()
    let model = await twoTopicModel(cli)
    model.draft = "For one"
    await model.selectThread("th_2")
    XCTAssertEqual(model.draft, "")
    model.draft = "For two"
    await model.selectThread("th_1")
    XCTAssertEqual(model.draft, "For one")

    cli.postDelay = 80_000_000
    cli.postError = AgnesCLIError.typed(code: "channel_sealed", message: "channel_sealed")
    model.draft = "Refused here"
    let sending = Task { await model.send() }
    await waitUntil { model.isSending }
    await model.selectThread("th_2")
    XCTAssertEqual(model.draft, "For two")
    XCTAssertFalse(model.isSending)
    await sending.value
    await model.selectThread("th_1")
    XCTAssertEqual(model.draft, "Refused here")
    XCTAssertEqual(
      model.actionError, Vocabulary.channelsNotPosted(reason: Vocabulary.channelsReasonSealed))

    cli.postError = nil
    model.draft = "Sent here"
    let posting = Task { await model.send() }
    await waitUntil { model.isSending }
    await model.selectThread("th_2")
    await posting.value
    await model.selectThread("th_1")
    XCTAssertEqual(model.draft, "")
    XCTAssertEqual(cli.posts.map(\.text), ["Refused here", "Sent here"])
  }

  func testReadingClearsTheMentionAndRefreshesTheRail() async {
    let cli = ChannelTestCLI()
    cli.railRows = [
      ChannelRailRow(
        id: "ch_1", name: "Costs", agentID: "a1", agentName: "Channel tester", unread: 5,
        mentioned: true)
    ]
    let channels = ChannelsModel(cli: cli, probe: CLIFeatureProbe())
    await channels.refresh(executable: executable, respectingBackoff: false, capability: .on)
    XCTAssertEqual(channels.rows.first?.mentioned, true)

    await channels.markRead(channelID: "ch_1", threadUnreadDelta: 2, executable: nil)
    XCTAssertEqual(channels.rows.first?.unread, 3)
    XCTAssertEqual(channels.rows.first?.mentioned, false)

    let callsBefore = cli.railCalls
    cli.railRows = [
      ChannelRailRow(id: "ch_1", name: "Costs", agentID: "a1", agentName: "Channel tester", unread: 3)
    ]
    await channels.markRead(channelID: "ch_1", threadUnreadDelta: 0, executable: executable)
    XCTAssertEqual(cli.railCalls, callsBefore + 1)
    XCTAssertEqual(channels.rows.first?.mentioned, false)
  }

  func testAFailedFirstLoadOfATopicShowsRetryAndKeepsPolling() async {
    let cli = ChannelTestCLI()
    cli.threads = [ChannelThread(id: "th_1", title: "One", messageCount: 1)]
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    cli.messagesErrors = [.commandFailed(exitCode: 1, standardError: "boom")]
    let model = ChannelModel(cli: cli, scheduler: ParkedScheduler())
    model.setVisible(true)
    await model.open(channelID: "ch_1", executable: executable)
    XCTAssertEqual(model.threadLoadError, Vocabulary.channelsLoadFailed)
    XCTAssertTrue(model.isPollLoopRunning)

    await model.retryThread()
    XCTAssertNil(model.threadLoadError)
    XCTAssertEqual(model.messages.map(\.seq), [1])
    model.setVisible(false)
  }

  func testReopeningAChannelRechecksAccessBeforeShowingAnything() async {
    let cli = ChannelTestCLI()
    cli.threads = [ChannelThread(id: "th_1", title: "One", messageCount: 1)]
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = ChannelModel(cli: cli, scheduler: ParkedScheduler())
    model.setVisible(true)
    await model.open(channelID: "ch_1", executable: executable)
    XCTAssertEqual(model.messages.map(\.seq), [1])

    model.setVisible(false)
    XCTAssertTrue(model.messages.isEmpty)
    cli.showError = .typed(code: "not_a_member", message: "not_a_member")
    await model.open(channelID: "ch_1", executable: executable)
    XCTAssertEqual(model.lockedReason, Vocabulary.channelsReasonNotAMember)
    XCTAssertTrue(model.messages.isEmpty)
    XCTAssertTrue(model.openThreads.isEmpty)

    cli.showError = nil
    model.setVisible(true)
    model.setVisible(false)
    await model.open(channelID: "ch_1", executable: executable)
    XCTAssertEqual(model.threadID, "th_1")
    XCTAssertEqual(model.messages.map(\.seq), [1])
  }

  func testAQueuedReloadOfTheOldChannelNeverOverridesANewSelection() async {
    let cli = ChannelTestCLI()
    cli.threads = [ChannelThread(id: "th_1", title: "One", messageCount: 1)]
    cli.pages = [ChannelMessagePage(messages: [message(1)], lastSeq: 1)]
    let model = ChannelModel(cli: cli, scheduler: ParkedScheduler())
    await model.open(channelID: "ch_1", executable: executable)
    model.setVisible(true)
    model.setVisible(false)
    model.setVisible(true)
    await model.open(channelID: "ch_2", executable: executable)
    try? await Task.sleep(nanoseconds: 150_000_000)
    XCTAssertEqual(model.channelID, "ch_2")
    XCTAssertEqual(model.channel?.id, "ch_2")
    model.setVisible(false)
  }

  func testAnUncertainPostWarningTravelsWithItsTopicsDraft() async {
    let cli = ChannelTestCLI()
    let model = await twoTopicModel(cli)
    cli.pages = [ChannelMessagePage(messages: [mine(2, "Totals?")], lastSeq: 2)]
    cli.postError = AgnesCLIError.commandFailed(exitCode: 1, standardError: "timed out")
    model.draft = "Totals?"
    await model.send()
    XCTAssertTrue(model.showsPossibleDuplicate)
    await model.selectThread("th_2")
    XCTAssertFalse(model.showsPossibleDuplicate)
    await model.selectThread("th_1")
    XCTAssertEqual(model.draft, "Totals?")
    XCTAssertTrue(model.showsPossibleDuplicate)
    model.discardDraft()
    XCTAssertEqual(model.draft, "")

    cli.pages = [ChannelMessagePage(messages: [], lastSeq: 2)]
    model.draft = "Margins?"
    await model.send()
    XCTAssertEqual(model.actionError, Vocabulary.channelsMayHavePosted)
    await model.selectThread("th_2")
    XCTAssertNil(model.actionError)
    await model.selectThread("th_1")
    XCTAssertEqual(model.draft, "Margins?")
    XCTAssertEqual(model.actionError, Vocabulary.channelsMayHavePosted)
  }
}

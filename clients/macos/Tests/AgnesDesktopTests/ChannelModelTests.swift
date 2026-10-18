import Foundation
import XCTest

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
  private var _posts: [(text: String, ask: Bool)] = []
  private var _reads: [Int] = []
  private var _railCalls = 0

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
  var posts: [(text: String, ask: Bool)] { locked { _posts } }
  var reads: [Int] { locked { _reads } }
  var railCalls: Int { locked { _railCalls } }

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
  func notifications(executable: URL, section: InboxSection, before: String?, limit: Int)
    async throws -> NotificationPage
  { NotificationPage(items: [], nextCursor: nil) }
  func agentConversations(executable: URL) async throws -> [AgentConversationRow] { [] }

  func channelRail(executable: URL) async throws -> [ChannelRailRow] {
    locked { _railCalls += 1 }
    return [ChannelRailRow(id: "ch_1", name: "Costs", agentID: "a1", agentName: "Channel tester")]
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
    locked {
      guard !_pages.isEmpty else { return ChannelMessagePage(messages: []) }
      return _pages.count > 1 ? _pages.removeFirst() : _pages[0]
    }
  }
  func postChannelMessage(executable: URL, threadID: String, text: String, ask: Bool) async throws
    -> ChannelPostResult
  {
    let delay = postDelay
    if delay > 0 { try? await Task.sleep(nanoseconds: delay) }
    let (result, error) = locked { () -> (ChannelPostResult, Error?) in
      _posts.append((text, ask))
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
      _ = try await client.postChannelMessage(executable: executable, threadID: "th_1", text: "hi", ask: true)
      XCTFail("a refused post must throw")
    } catch let refusal as ChannelPostRefusal {
      XCTAssertEqual(refusal.code, "channel_thread_busy")
      XCTAssertEqual(refusal.stored.seq, 5)
    } catch {
      XCTFail("expected a stored refusal, got \(error)")
    }

    runner.stdout = #"{"error": "channel_sealed", "message": "channel_sealed"}"#
    do {
      _ = try await client.postChannelMessage(executable: executable, threadID: "th_1", text: "hi", ask: true)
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
}

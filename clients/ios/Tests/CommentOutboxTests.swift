import AgnesCore
import XCTest

@testable import AgnesPhone

@MainActor
final class CommentOutboxTests: XCTestCase {
  private let origin = "https://agnes.example.com"
  private let lost = APIError.transport("timed out")
  private var root: URL!
  private var drafts: CommentDraftStore!
  private var fake: FakeComments!
  private var accounts: [Account] = []
  private var online = true
  private var now = Date(timeIntervalSince1970: 1_800_000_000)
  private var finished: [[Int]] = []
  private var expired: [Account] = []
  private var outbox: CommentOutbox!

  override func setUp() async throws {
    root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
    fake = FakeComments(Make.listing([Make.thread("t1")]))
    accounts = [account()]
    online = true
    finished = []
    expired = []
    relaunch()
  }

  override func tearDown() async throws {
    online = false
    try? FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: folder.path)
    try? FileManager.default.removeItem(at: root)
  }

  private func session(_ email: String = "a@example.com") -> AuthSession {
    AuthSession(origin: origin, token: "t", tokenID: "tok-\(email)", email: email, expiresAt: nil)
  }

  private func account(_ email: String = "a@example.com") -> Account {
    Account(session: session(email), credential: "c-\(email)")
  }

  private func relaunch() {
    drafts = CommentDraftStore(root: root)
    outbox = CommentOutbox(
      drafts: drafts, backend: { [unowned self] _ in fake }, now: { [unowned self] in now },
      sleep: { _ in try? await Task.sleep(for: .seconds(3600)) }, checkDelays: [0])
    outbox.accounts = { [unowned self] in accounts }
    outbox.mayRun = { [unowned self] in online }
    outbox.onFinished = { [unowned self] in finished.append([$0, $1]) }
    outbox.onUnauthorized = { [unowned self] in expired.append($0) }
  }

  private var scope: CommentDraftScope { drafts.scope(for: session()) }

  private var folder: URL {
    root.appendingPathComponent(CommentDraftStore.path(origin, CommentDraftStore.owner(of: session())))
  }

  private func composer(
    _ artifact: String = "a1", threadID: String? = nil, anchor: PassageAnchor? = nil, offline: Bool = true
  ) -> CommentComposer {
    CommentComposer(
      shown: CommentTarget(
        artifactID: artifact, artifactTitle: "Plan", pageID: nil, pageTitle: "Home Page", version: 3, anchor: anchor),
      threadID: threadID, backend: fake, drafts: scope, ready: { true }, later: { offline }, onPosted: {},
      onRefused: {}, onUnauthorized: {}, checkDelays: [.zero], now: { [unowned self] in now })
  }

  @discardableResult
  private func queue(_ text: String, _ artifact: String = "a1", threadID: String? = nil) -> CommentComposer {
    let composer = composer(artifact, threadID: threadID)
    let was = online
    online = false
    composer.edit(text)
    composer.sendLater()
    online = was
    now += 1
    return composer
  }

  private func run(after seconds: TimeInterval = 0) async {
    now += seconds
    outbox.wake()
    await outbox.running?.value
  }

  private func key(_ artifact: String = "a1", threadID: String? = nil) -> CommentDraftKey {
    CommentDraftKey(artifactID: artifact, pageID: nil, threadID: threadID)
  }

  private func state(_ artifact: String = "a1") -> WaitingComment.State? {
    scope.waiting.first { $0.place.artifactID == artifact }?.state
  }

  private func reason(_ artifact: String) -> String? {
    guard case .refused(let reason) = state(artifact), !reason.isEmpty else { return nil }
    return reason
  }

  private func untilPosting() async {
    let end = ContinuousClock.now.advanced(by: .seconds(30))
    while fake.hold == nil {
      guard ContinuousClock.now < end else { return XCTFail("timed out") }
      try? await Task.sleep(for: .milliseconds(5))
    }
  }

  func testAQueuedCommentIsPostedOnceOnItsVersionAlsoWithoutASavedCopy() async {
    queue("Please fix")
    await run()
    await run(after: 600)
    XCTAssertEqual(fake.posted.map(\.body), ["Please fix"])
    XCTAssertEqual(fake.posted.map(\.target.version), [3])
    XCTAssertEqual(scope.waiting, [])
    XCTAssertEqual(finished, [[1, 0]])
    XCTAssertEqual(outbox.posted?.artifactID, "a1")
  }

  func testNothingIsSentOfflineOrInTheBackground() async {
    queue("Please fix")
    online = false
    await run()
    XCTAssertEqual(fake.asked, [])
    XCTAssertEqual(state(), .queued(nil))
  }

  func testTypingAndDraftsOfOlderBuildsAreNeverSentByThemselves() async {
    let typed = composer()
    typed.edit("Half a thou")
    typed.flush()
    var old = CommentDraft(text: "Saved by an older build", version: 3)
    old.place = CommentPlace(artifactID: "a2", pageID: nil, threadID: nil)
    old.later = true
    XCTAssertTrue(scope.save(old, for: key("a2")))
    await run()
    XCTAssertEqual(fake.posted.count, 0)
    XCTAssertEqual(scope.waiting.map(\.state), [.notSent, .notSent])
  }

  func testAFailedDiskWriteIsNotAnnouncedAsQueuedAndAQueuedAttemptThatCannotBeStoredIsNotPosted() async throws {
    queue("Stored")
    try FileManager.default.setAttributes([.posixPermissions: 0o555], ofItemAtPath: folder.path)
    let composer = composer("a2")
    composer.edit("Please fix")
    composer.sendLater()
    XCTAssertEqual(composer.savedCount, 0)
    XCTAssertFalse(composer.isQueued)
    XCTAssertEqual(composer.message, CommentText.notQueued)
    await run()
    XCTAssertEqual(fake.posted.count, 0)
    try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: folder.path)
    await run(after: 60)
    XCTAssertEqual(fake.posted.map(\.body), ["Stored"])
  }

  func testALostAnswerThatArrivedIsFoundAndNotPostedAgain() async {
    fake.postError = lost
    fake.landsDespiteError = true
    queue("Please fix")
    await run()
    XCTAssertEqual(fake.posted.count, 1)
    XCTAssertEqual(scope.waiting, [])
  }

  func testAnUnknownOutcomeIsOnlyLookedUpAndNeverPostedAgainByItself() async {
    for error in [lost, APIError.server(status: 502, code: nil, message: nil)] {
      fake.postError = error
      queue("Please fix")
      await run()
      XCTAssertEqual(state(), .unconfirmed(nil))
      fake.postError = nil
      let posted = fake.posted.count
      await run(after: 3600)
      await run(after: 3600)
      XCTAssertEqual(fake.posted.count, posted)
      XCTAssertEqual(state(), .unconfirmed(nil))
      fake.listing.threads.append(Make.thread("late\(posted)", body: "Please fix", mine: true))
      await run(after: 3600)
      XCTAssertEqual(fake.posted.count, posted)
      XCTAssertEqual(scope.waiting, [])
    }
  }

  func testAnAppKilledBetweenTheAttemptAndTheAnswerOnlyLooks() async {
    queue("Please fix")
    fake.holdsPosts = true
    outbox.wake()
    await untilPosting()
    let killed = try? Data(contentsOf: folder.appendingPathComponent(key().name + ".json"))
    accounts = []
    fake.postError = lost
    fake.hold?.resume()
    await outbox.running?.value
    try? killed?.write(to: folder.appendingPathComponent(key().name + ".json"))
    fake.holdsPosts = false
    fake.postError = nil
    accounts = [account()]
    relaunch()
    XCTAssertEqual(state(), .unconfirmed(nil))
    await run()
    XCTAssertEqual(fake.posted.count, 1)
    XCTAssertEqual(state(), .unconfirmed(nil))
  }

  func testAnEditWithdrawsTheConsentAtOnceAndKeepsThePlaceInTheOrder() async {
    let first = queue("First", "a1")
    queue("Second", "a2")
    first.edit("First, changed")
    XCTAssertEqual(state("a1"), .notSent)
    await run()
    XCTAssertEqual(fake.posted.map(\.body), ["Second"])
    queue("Third", "a3")
    first.sendLater()
    await run()
    XCTAssertEqual(fake.posted.map(\.body), ["Second", "First, changed", "Third"])
  }

  func testAnEditOrADiscardWhileSendingChangesNothing() async {
    let composer = queue("Please fix")
    fake.holdsPosts = true
    outbox.wake()
    await untilPosting()
    composer.edit("Changed")
    XCTAssertEqual(composer.text, "Please fix")
    XCTAssertEqual(composer.phase, .checking)
    XCTAssertFalse(scope.discard(key()))
    XCTAssertEqual(state(), .sending)
    fake.hold?.resume()
    await outbox.running?.value
    await composer.work?.value
    XCTAssertEqual(composer.text, "")
    XCTAssertEqual(composer.phase, .editing)
    XCTAssertEqual(fake.posted.map(\.body), ["Please fix"])
    XCTAssertEqual(scope.waiting, [])
  }

  func testADiscardedCommentIsNeverSent() async {
    queue("Please fix")
    XCTAssertTrue(scope.discard(key()))
    await run()
    XCTAssertEqual(fake.posted.count, 0)
  }

  func testSigningOutBeforeThePostSendsNothingAndDuringItLeavesNothing() async {
    queue("Before", "a1")
    fake.laterError = nil
    outbox.wake()
    accounts = []
    drafts.purge(origin: origin)
    await outbox.running?.value
    XCTAssertEqual(fake.posted.count, 0)
    accounts = [account()]
    queue("During", "a2")
    fake.holdsPosts = true
    outbox.wake()
    await untilPosting()
    accounts = []
    drafts.purge(origin: origin)
    fake.hold?.resume()
    await outbox.running?.value
    XCTAssertEqual(fake.posted.count, 1)
    XCTAssertEqual(finished, [])
    XCTAssertEqual(scope.waiting, [])
  }

  func testAnotherAccountNeverSendsAndAnExpiredSignInKeepsItForTheSamePerson() async {
    queue("Mine")
    accounts = [account("b@example.com")]
    await run()
    XCTAssertEqual(fake.asked, [])
    accounts = [account()]
    fake.laterError = APIError.unauthorized
    await run()
    XCTAssertEqual(expired, accounts)
    XCTAssertEqual(state(), .queued(nil))
    fake.laterError = nil
    accounts = [Account(session: session(), credential: "new")]
    await run()
    XCTAssertEqual(fake.posted.map(\.body), ["Mine"])
  }

  func testARefusalKeepsTheTextWithItsReasonAndStopsWithoutBlockingTheNext() async throws {
    let refusals: [Error] = [
      APIError.server(status: 403, code: "insufficient_level", message: nil),
      APIError.server(status: 404, code: "not_found", message: nil),
      APIError.server(status: 409, code: "invalid_state", message: "this artifact is in the bin"),
      APIError.server(status: 422, code: "anchor_not_found", message: nil),
    ]
    var reasons: [String] = []
    for (index, refusal) in refusals.enumerated() {
      let artifact = "r\(index)"
      fake.postError = refusal
      queue("Text", artifact)
      await run()
      reasons.append(try XCTUnwrap(reason(artifact)))
    }
    XCTAssertEqual(Set(reasons).count, refusals.count)
    XCTAssertTrue(reasons[2].contains("this artifact is in the bin"))
    fake.postError = nil
    let posted = fake.posted.count
    await run(after: 100_000)
    XCTAssertEqual(fake.posted.count, posted)
    queue("Next", "a9")
    await run()
    XCTAssertEqual(fake.posted.last?.body, "Next")
  }

  func testRevokedAccessAndTheSwitchTurnedOffAreRefusedBeforeAnythingIsPosted() async {
    queue("Text", "a1")
    fake.takesLater = false
    await run()
    XCTAssertNotNil(reason("a1"))
    fake.takesLater = true
    fake.laterError = APIError.server(status: 404, code: "artifact_not_found", message: nil)
    queue("Text", "a2")
    await run(after: 3600)
    XCTAssertNotNil(reason("a2"))
    XCTAssertEqual(fake.posted.count, 0)
  }

  func testTooManyRequestsAndAFailingServerWaitAndAreTriedAgain() async {
    fake.postError = APIError.rateLimited(retryAfterSeconds: 300)
    queue("Text")
    await run()
    XCTAssertEqual(state(), .queued(CommentText.tooManyLater))
    fake.postError = nil
    relaunch()
    await run(after: 120)
    XCTAssertEqual(fake.posted.count, 1)
    await run(after: 300)
    XCTAssertEqual(fake.posted.count, 2)
    fake.laterError = APIError.server(status: 503, code: nil, message: nil)
    queue("Text", "a2")
    await run()
    let asked = fake.asked.count
    await run(after: 10)
    XCTAssertEqual(fake.asked.count, asked)
    fake.laterError = nil
    await run(after: 60)
    XCTAssertEqual(fake.posted.count, 3)
    XCTAssertEqual(scope.waiting, [])
  }

  func testARequestThatNeverLeftThePhoneIsTriedAgainAfterTheReconnection() async {
    fake.postError = CommentNotSent()
    queue("Text")
    await run()
    XCTAssertEqual(state(), .queued(nil))
    XCTAssertNil(scope.load(key())?.attempt)
    fake.postError = nil
    await run()
    XCTAssertEqual(fake.posted.count, 1)
    outbox.reconnected()
    await outbox.running?.value
    XCTAssertEqual(fake.posted.count, 2)
    XCTAssertEqual(scope.waiting, [])
  }

  func testCommentsGoOldestFirstAndAWaitingOneHoldsBackOnlyItsOwnArtifact() async {
    queue("One", "a1")
    queue("Reply", "a1", threadID: "t1")
    queue("Two", "a2")
    fake.postError = APIError.rateLimited(retryAfterSeconds: nil)
    fake.whilePosting = { [unowned self] in if fake.posted.count == 2 { fake.postError = nil } }
    await run()
    XCTAssertEqual(fake.posted.map(\.body), ["One", "Two"])
    XCTAssertEqual(fake.replied, [])
    await run(after: 3600)
    XCTAssertEqual(fake.posted.map(\.body), ["One", "Two", "One"])
    XCTAssertEqual(fake.replied, ["Reply"])
  }

  func testQueuedAndRefusedCommentsNeverExpireWhileOrdinaryDraftsDo() async {
    queue("Queued", "a1")
    XCTAssertTrue(scope.save(CommentDraft(text: "Draft", version: 3), for: key("a2")))
    drafts.prune(now: Date().addingTimeInterval(CommentDraftStore.maxAge * 3))
    XCTAssertEqual(scope.load(key("a1"))?.text, "Queued")
    XCTAssertNil(scope.load(key("a2")))
  }

  func testAnEditedUnconfirmedCommentIsNotQueuedByOfflineSend() async throws {
    fake.postError = lost
    queue("Text")
    await run()
    let offline = composer()
    offline.restore()
    XCTAssertEqual(offline.phase, .unconfirmed(checked: false))
    offline.editAgain()
    offline.edit("Text, changed")
    offline.sendLater()
    XCTAssertFalse(offline.isQueued)
    fake.postError = nil
    await run(after: 7200)
    XCTAssertEqual(fake.posted.count, 1)
    XCTAssertEqual(state(), .unconfirmed(nil))
    let live = composer(offline: false)
    live.restore()
    await live.work?.value
    live.editAgain()
    live.send()
    await live.work?.value
    XCTAssertEqual(fake.posted.map(\.body), ["Text", "Text, changed"])
    XCTAssertEqual(scope.waiting, [])
  }

  func testAnOlderComposerNeverOverwritesADraftAnotherOneSavedOrSent() async {
    let stale = composer()
    stale.edit("Older text")
    queue("Newer text")
    stale.flush()
    XCTAssertEqual(scope.load(key())?.text, "Newer text")
    XCTAssertEqual(state(), .queued(nil))
    stale.edit("Older text, more")
    XCTAssertEqual(stale.text, "Newer text")

    let late = composer(offline: false)
    late.restore()
    late.edit("Pending")
    late.flush()
    let sender = composer(offline: false)
    sender.restore()
    late.edit("Pending, changed")
    sender.send()
    await sender.work?.value
    late.flush()
    XCTAssertNil(scope.load(key()))
    XCTAssertEqual(fake.posted.map(\.body), ["Pending"])
  }

  func testAnOlderComposerNeverBringsBackADiscardedDraft() {
    let first = composer()
    first.edit("Text")
    first.flush()
    let second = composer()
    second.restore()
    second.edit("Text, pending")
    first.discard()
    second.flush()
    XCTAssertNil(scope.load(key()))
    XCTAssertEqual(scope.waiting, [])
  }

  func testADiscardBeforeTheFirstSaveAlsoStopsAnOlderComposer() {
    let first = composer()
    let second = composer()
    first.edit("Text")
    second.edit("Other text")
    first.discard()
    second.flush()
    XCTAssertNil(scope.load(key()))
    XCTAssertEqual(scope.waiting, [])
  }

  func testARefusedLookUpStopsKeepsTheAttemptAndSaysWhy() async {
    let refusals: [(Int, String, String)] = [
      (403, "forbidden", CommentText.closed), (404, "artifact_not_found", CommentText.targetGone),
      (409, "invalid_state", "in the bin (409)"),
    ]
    for (index, refusal) in refusals.enumerated() {
      let artifact = "r\(index)"
      fake.postError = lost
      queue("Text", artifact)
      await run()
      fake.postError = nil
      fake.readError = APIError.server(status: refusal.0, code: refusal.1, message: "in the bin")
      await run(after: 3600)
      XCTAssertEqual(state(artifact), .unconfirmed(refusal.2))
      XCTAssertNotNil(scope.load(key(artifact))?.attempt)
      let reads = fake.reads
      fake.readError = nil
      await run(after: 7200)
      XCTAssertEqual(fake.reads, reads)
      XCTAssertEqual(fake.posted.count, index + 1)
    }
  }

  func testATooManyRequestsAnswerToTheLookUpOnlyWaits() async {
    fake.postError = lost
    queue("Text")
    await run()
    fake.readError = APIError.rateLimited(retryAfterSeconds: 300)
    await run(after: 60)
    XCTAssertEqual(state(), .unconfirmed(nil))
    fake.readError = nil
    fake.listing.threads.append(Make.thread("late", body: "Text", mine: true))
    await run(after: 600)
    XCTAssertEqual(scope.waiting, [])
    XCTAssertEqual(fake.posted.count, 1)
  }

  func testACommentWithOtherMentionsIsNotTakenForTheLostOne() async {
    fake.postError = lost
    queue("Text")
    await run()
    var other = Make.thread("other", body: "Text", mine: true)
    other.mentions = ["bob"]
    fake.listing.threads.append(other)
    await run(after: 3600)
    XCTAssertEqual(state(), .unconfirmed(nil))
    var same = Make.thread("same", body: "Text", mine: true)
    same.mentions = []
    fake.listing.threads.append(same)
    await run(after: 3600)
    XCTAssertEqual(scope.waiting, [])
  }

  private let anchor = PassageAnchor(exact: "Costs fall")

  private func model(_ target: CommentTarget, offline: Bool = true, for session: AuthSession? = nil) -> ArtifactCommentsModel {
    let model = ArtifactCommentsModel(
      target: target, backend: offline ? OfflineCommentsBackend() : fake,
      drafts: drafts.scope(for: session ?? self.session()), readSaved: offline ? { nil } : nil,
      marksShownVersion: offline, onUnauthorized: {})
    model.wasPosted = { [unowned self] in outbox.sent.contains($0) }
    return model
  }

  private func shown(_ version: Int = 3, page: String? = nil) -> CommentTarget {
    CommentTarget(artifactID: "a1", artifactTitle: "Plan", pageID: page, pageTitle: "Home Page", version: version)
  }

  private func sendOffline(_ model: ArtifactCommentsModel, _ text: String = "Since when?") -> CommentComposer {
    online = false
    let composer = model.composer(threadID: nil, anchor: anchor)
    composer.edit(text)
    composer.sendLater()
    online = true
    return composer
  }

  private func ids(_ model: ArtifactCommentsModel) -> [String]? { model.passageMarks.map(\.id) }

  func testOnlyASentPassageCommentOfThisPageVersionAndAccountIsMarked() async {
    let offline = model(shown())
    await offline.reload()
    let typed = offline.composer(threadID: nil, anchor: anchor)
    typed.edit("Half a thou")
    typed.flush()
    offline.outboxChanged()
    XCTAssertEqual(ids(offline), [])
    let turn = drafts.turn
    typed.edit("Since when?")
    online = false
    typed.sendLater()
    XCTAssertGreaterThan(drafts.turn, turn)
    offline.outboxChanged()
    XCTAssertEqual(offline.passageMarks.map(\.isWaiting), [true])
    XCTAssertEqual(offline.passageMarks.map(\.anchor), [anchor])
    XCTAssertEqual(ids(offline).flatMap(\.first).flatMap(offline.waiting(markID:))?.text, "Since when?")
    queue("On the document")
    queue("A reply", threadID: "t1")
    relaunch()
    for (other, count) in [(shown(), 1), (shown(4), 0), (shown(page: "pg_1"), 0)] {
      let model = model(other)
      await model.reload()
      XCTAssertEqual(ids(model)?.count, count)
      XCTAssertEqual(model.waiting.count, 3)
    }
    let stranger = model(shown(), for: session("b@example.com"))
    await stranger.reload()
    XCTAssertEqual(ids(stranger), [])
    let edited = model(shown())
    await edited.reload()
    let composer = edited.composer(threadID: nil, anchor: anchor)
    composer.restore()
    composer.edit("Since when, exactly?")
    edited.outboxChanged()
    XCTAssertEqual(ids(edited), [])
    composer.sendLater()
    edited.outboxChanged()
    XCTAssertEqual(ids(edited)?.count, 1)
    edited.discard(edited.waiting.first { $0.anchor != nil }!)
    XCTAssertEqual(ids(edited), [])
    XCTAssertEqual(edited.leaving, [])
  }

  func testARefusedOrUnconfirmedCommentStaysMarkedAndOneTheServerListsIsNotMarkedTwice() async {
    let live = model(shown(), offline: false)
    await live.reload()
    _ = sendOffline(model(shown()))
    fake.postError = lost
    await run()
    live.outboxChanged()
    XCTAssertEqual(live.waiting.map(\.state), [.unconfirmed(nil)])
    XCTAssertEqual(ids(live)?.count, 1)
    fake.listing.threads.append(Make.thread("late", body: "Since when?", quote: "Costs fall", mine: true))
    await live.reload()
    XCTAssertEqual(ids(live), ["late"])
    fake.listing.threads.removeAll { $0.id == "late" }
    XCTAssertTrue(scope.discard(CommentDraftKey(artifactID: "a1", pageID: nil, threadID: nil, anchor: anchor)))
    fake.postError = APIError.server(status: 403, code: "insufficient_level", message: nil)
    _ = sendOffline(model(shown()))
    await run()
    await live.reload()
    XCTAssertEqual(live.waiting.map(\.state), [.refused(CommentText.closed)])
    XCTAssertEqual(live.passageMarks.map(\.isWaiting), [true])
  }

  func testAPostedCommentKeepsItsMarkUntilTheListShowsTheOrdinaryOne() async {
    let live = model(shown(), offline: false)
    await live.reload()
    _ = sendOffline(model(shown()))
    live.outboxChanged()
    let waiting = ids(live)
    XCTAssertEqual(waiting?.count, 1)
    await run()
    live.outboxChanged()
    XCTAssertEqual(live.waiting, [])
    XCTAssertEqual(ids(live), waiting)
    await live.reload()
    XCTAssertEqual(ids(live), ["new1"])
    XCTAssertEqual(live.leaving, [])

    let byHand = model(shown(), offline: false)
    fake.listing.threads = []
    await byHand.reload()
    _ = sendOffline(model(shown()), "By hand")
    byHand.outboxChanged()
    let composer = byHand.composer(threadID: nil, anchor: anchor)
    composer.restore()
    composer.send()
    await composer.work?.value
    XCTAssertEqual(ids(byHand), ["new2"])
  }

  func testTheLastWaitingMarkIsClearedWhileTheListWasNeverRead() async {
    fake.readError = lost
    let live = model(shown(), offline: false)
    _ = sendOffline(model(shown()))
    await live.reload()
    XCTAssertNil(live.listing)
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot("Intro. Costs fall.")
    script.answers[PassageScript.mark] = NSNumber(value: true)
    let reader = PassageReader(markDelays: [.zero])
    reader.attach(script)
    await reader.mark(live.passageMarks)
    XCTAssertEqual(reader.places.count, 1)
    live.discard(live.waiting[0])
    XCTAssertEqual(live.passageMarks, [])
    await reader.mark(live.passageMarks)
    XCTAssertEqual(script.calls.last?.body, PassageScript.clear)
  }

  func testAPostedMarkOpensTheCommentsWhileTheListCannotBeRead() async throws {
    let live = model(shown(), offline: false)
    await live.reload()
    _ = sendOffline(model(shown()))
    live.outboxChanged()
    let mark = try XCTUnwrap(ids(live)?.first)
    XCTAssertEqual(live.path(markID: mark), [.passage(PassageSelection(anchor: anchor))])
    await run()
    live.outboxChanged()
    fake.readError = lost
    await live.reload()
    guard case .failed = live.phase else { return XCTFail("not failed") }
    XCTAssertEqual(ids(live), [mark])
    XCTAssertEqual(live.path(markID: mark), [])
    XCTAssertNil(live.path(markID: "waiting/other"))
    fake.readError = nil
    await live.reload()
    XCTAssertEqual(ids(live), ["new1"])
    XCTAssertNil(live.path(markID: mark))
  }

  func testTheReturnOfTheServerReadsOnlyAFailedLiveListAndReplacesTheKeptMark() async {
    let live = model(shown(), offline: false)
    await live.reload()
    _ = sendOffline(model(shown()))
    live.outboxChanged()
    await run()
    live.outboxChanged()
    fake.readError = APIError.normalize(status: 503, body: Data(#"{"error":"server_upgrading"}"#.utf8), retryAfter: nil)
    await live.reload()
    XCTAssertEqual(live.passageMarks.map(\.isWaiting), [true])
    fake.readError = nil
    await live.serverReturned()
    XCTAssertEqual(ids(live), ["new1"])
    XCTAssertEqual(live.phase, .loaded)
    let reads = fake.reads
    await live.serverReturned()
    let saved = model(shown())
    await saved.reload()
    await saved.serverReturned()
    XCTAssertEqual(fake.reads, reads)
    XCTAssertEqual(fake.posted.count, 1)
  }

  func testAReadPendingWhenTheServerReturnsIsTriedOnceMoreWhenItFails() async {
    for fails in [true, false] {
      let live = model(shown(), offline: false)
      fake.readError = nil
      fake.holdsReads = true
      fake.heldRead = nil
      let before = fake.reads
      let reading = Task { await live.reload() }
      while fake.heldRead == nil { await Task.yield() }
      await live.serverReturned()
      XCTAssertEqual(fake.reads, before + 1)
      if fails { fake.readError = lost }
      fake.holdsReads = false
      fake.heldRead?.resume()
      await reading.value
      XCTAssertEqual(fake.reads, before + (fails ? 2 : 1))
      XCTAssertEqual(live.isStale, fails)
      fake.readError = nil
      await live.serverReturned()
      XCTAssertEqual(live.phase, .loaded)
      XCTAssertFalse(live.isStale)
      XCTAssertEqual(fake.reads, before + (fails ? 3 : 1))
    }
  }

  func testTheCommentsButtonSaysWhatWaits() {
    XCTAssertEqual(CommentText.buttonLabel(2, waiting: 1), "Comments, 2 open, 1 waiting to be posted")
    XCTAssertEqual(CommentText.buttonLabel(nil), "Comments")
  }
}

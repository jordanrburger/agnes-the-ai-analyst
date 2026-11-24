import AgnesCore
import XCTest

@testable import AgnesPhone

final class FakeComments: CommentsBackend, @unchecked Sendable {
  var listing: CommentListing
  var postError: Error?
  var readError: Error?
  var statusError: Error?
  var landsDespiteError = false
  var whilePosting: (() -> Void)?
  var hold: CheckedContinuation<Void, Never>?
  var holdsPosts = false
  private(set) var posted: [(target: CommentTarget, body: String, mentions: [String])] = []
  private(set) var replied: [String] = []
  private(set) var moves: [(status: CommentStatus, version: Int?, note: String?)] = []

  init(_ listing: CommentListing) { self.listing = listing }

  func comments(artifactID: String, pageID: String?) async throws -> CommentListing {
    if let readError { throw readError }
    return listing
  }

  func comment(artifactID: String, threadID: String) async throws -> CommentThread {
    if let readError { throw readError }
    guard let thread = listing.threads.first(where: { $0.id == threadID }) else {
      throw APIError.server(status: 404, code: "not_found", message: nil)
    }
    return thread
  }

  func postComment(_ target: CommentTarget, body: String, mentions: [String]) async throws {
    posted.append((target, body, mentions))
    whilePosting?()
    if holdsPosts { await withCheckedContinuation { hold = $0 } }
    if postError == nil || landsDespiteError {
      listing.threads.insert(
        Make.thread(
          "new\(posted.count)", body: body, version: target.version, pageID: target.pageID ?? "home", mine: true),
        at: 0)
    }
    if let postError { throw postError }
  }

  func postReply(artifactID: String, threadID: String, body: String, mentions: [String]) async throws {
    replied.append(body)
    if postError == nil || landsDespiteError,
      let index = listing.threads.firstIndex(where: { $0.id == threadID })
    {
      let reply = Make.reply("r\(replied.count)", body: body, author: "me")
      listing.threads[index] = Make.thread(threadID, replies: listing.threads[index].replies + [reply])
    }
    if let postError { throw postError }
  }

  func setCommentStatus(
    artifactID: String, threadID: String, status: CommentStatus, addressedIn: Int?, note: String?
  ) async throws {
    moves.append((status, addressedIn, note))
    if let statusError { throw statusError }
  }

  func mentionable(artifactID: String, query: String, threadID: String?) async throws -> [CommentPerson] { [] }
  func commentHeadVersion(artifactID: String, pageID: String?) async throws -> Int? { 5 }
  func accountID() async throws -> String { "me" }
}

enum Make {
  static func thread(
    _ id: String, body: String = "text", version: Int = 3, pageID: String? = "home", status: CommentStatus = .open,
    quote: String? = nil, mine: Bool = false, replies: [CommentReply] = []
  ) -> CommentThread {
    CommentThread(
      id: id, pageID: pageID, pageCanonicalID: nil, version: version, quote: quote, title: nil, body: body,
      authorName: "Ann", createdAt: nil, status: status, addressedInVersion: nil, statusNote: nil,
      origin: "comment", mine: mine, stale: false, replies: replies)
  }

  static func reply(_ id: String, body: String, author: String) -> CommentReply {
    CommentReply(id: id, body: body, authorID: author, authorName: author, createdAt: nil)
  }

  static func listing(
    _ threads: [CommentThread] = [], mayComment: Bool = true, mayModerate: Bool = false
  ) -> CommentListing {
    CommentListing(threads: threads, seesEveryone: true, mayComment: mayComment, mayModerate: mayModerate)
  }

  static func target(version: Int = 3, pageID: String? = nil) -> CommentTarget {
    CommentTarget(
      artifactID: "a1", artifactTitle: "Plan", pageID: pageID, pageTitle: "Home Page", version: version)
  }
}

@MainActor
final class ArtifactCommentsTests: XCTestCase {
  private var root: URL!
  private var store: CommentDraftStore!
  private let session = AuthSession(
    origin: "https://agnes.example.com", token: "t", tokenID: "tok", email: "Ann@example.com", expiresAt: nil)
  private let lost = APIError.transport("timed out")

  override func setUp() async throws {
    root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
    store = CommentDraftStore(root: root)
  }

  override func tearDown() async throws {
    try? FileManager.default.removeItem(at: root)
  }

  private func json(_ text: String) -> JSONValue {
    try! JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
  }

  private func composer(
    _ backend: FakeComments, shown: CommentTarget = Make.target(), threadID: String? = nil,
    onUnauthorized: @escaping () -> Void = {}
  ) -> CommentComposer {
    CommentComposer(
      shown: shown, threadID: threadID, backend: backend, drafts: store.scope(for: session),
      known: { [weak backend] in backend?.listing }, onPosted: {}, onRefused: {}, onUnauthorized: onUnauthorized,
      checkDelays: [.zero])
  }

  private var draft: CommentDraft? {
    store.scope(for: session).load(CommentDraftKey(artifactID: "a1", pageID: nil, threadID: nil))
  }

  func testTheListingLeavesOutFormAnswersAndAnUnknownServerAnswerNeverWidensRightsOrScope() {
    let listing = CommentListing.decode(
      json(
        """
        {"data": [
          {"id": "t1", "status": "open", "origin": "comment", "kind": "passage", "selector": {"exact": "quote"},
           "anchor_stale": true, "future": 1, "replies": [{"id": "r1", "body": "x"}, {"body": "no id"}]},
          {"id": "t2", "status": "open", "origin": "form", "kind": "document"},
          {"id": "t3", "status": "parked", "kind": "document"},
          {"status": "open"}
        ]}
        """))
    XCTAssertEqual(listing?.threads.map(\.id), ["t3", "t1"])
    XCTAssertEqual(listing?.openCount, 1)
    XCTAssertEqual(listing?.passages(.open).first?.stale, true)
    XCTAssertEqual(listing?.passages(.open).first?.replies.count, 1)
    XCTAssertEqual(listing?.seesEveryone, false)
    XCTAssertEqual(listing?.mayComment, false)
    XCTAssertEqual(listing?.mayModerate, false)
    XCTAssertEqual(listing.map { CommentAction.available($0.threads[0], mayModerate: true) }, [])
    XCTAssertNil(CommentListing.decode(json("{}")))
  }

  func testOnlyAModeratorMovesAThreadAndAnAuthorOnlyWithdrawsTheirOwnOpenOne() {
    let open = Make.thread("t", mine: true)
    let closed = Make.thread("t", status: .addressed, mine: true)
    XCTAssertEqual(CommentAction.available(open, mayModerate: true), [.markAddressed, .dismiss])
    XCTAssertEqual(CommentAction.available(closed, mayModerate: true), [.reopen])
    XCTAssertEqual(CommentAction.available(open, mayModerate: false), [.withdraw])
    XCTAssertEqual(CommentAction.available(closed, mayModerate: false), [])
    XCTAssertEqual(CommentAction.available(Make.thread("t"), mayModerate: false), [])
  }

  func testACommentIsRenderedWithoutImagesOrDiagramsAndItsLinksStayOnSafeSchemes() {
    let blocks = CommentMarkdown.blocks("![x](https://evil.example/p.png)\n\n```mermaid\ngraph TD\n```")
    for block in blocks {
      if case .image = block { XCTFail("image") }
      if case .svg = block { XCTFail("svg") }
      if case .code(let language, _) = block { XCTAssertNil(language) }
    }
    XCTAssertTrue(CommentMarkdown.mayOpen(URL(string: "https://example.com/a")!))
    XCTAssertTrue(CommentMarkdown.mayOpen(URL(string: "mailto:a@example.com")!))
    for raw in ["http://example.com", "javascript:alert(1)", "shortcuts://run", "https://good@evil.example/", "/x"] {
      XCTAssertFalse(CommentMarkdown.mayOpen(URL(string: raw)!), raw)
    }
  }

  func testACommentGoesToTheVersionCapturedWhenComposingStartedEvenWhenANewerOneIsOnScreen() async {
    let backend = FakeComments(Make.listing())
    let first = composer(backend, shown: Make.target(version: 3))
    first.edit("Please fix")
    first.flush()
    let second = composer(backend, shown: Make.target(version: 5))
    second.restore()
    XCTAssertEqual(second.target.version, 3)
    second.send()
    await second.work?.value
    XCTAssertEqual(backend.posted.map(\.target.version), [3])
    XCTAssertNil(draft)
  }

  func testALostAnswerIsCheckedAndNeverPostedTwice() async {
    let backend = FakeComments(Make.listing([Make.thread("old", body: "Please fix", mine: true)]))
    backend.postError = lost
    backend.landsDespiteError = true
    let composer = composer(backend)
    composer.edit("  Please fix\n")
    composer.send()
    composer.send()
    XCTAssertNotNil(draft?.attempt)
    await composer.work?.value
    XCTAssertEqual(backend.posted.map(\.body), ["Please fix"])
    XCTAssertEqual(composer.postedCount, 1)
    XCTAssertEqual(composer.phase, .editing)
    XCTAssertNil(draft)
  }

  func testACommentThatDidNotArriveIsOfferedAgainAndCheckedOnceMoreBeforeItIsSent() async {
    let backend = FakeComments(Make.listing([Make.thread("old", body: "Please fix", mine: true)]))
    backend.postError = lost
    let composer = composer(backend)
    composer.edit("Please fix")
    composer.send()
    await composer.work?.value
    XCTAssertEqual(composer.phase, .unconfirmed(checked: true))
    composer.edit("changed")
    XCTAssertEqual(composer.text, "Please fix")

    backend.readError = lost
    composer.tryAgain()
    await composer.work?.value
    XCTAssertEqual(backend.posted.count, 1)
    XCTAssertEqual(composer.phase, .unconfirmed(checked: false))

    backend.readError = nil
    backend.listing.threads.append(Make.thread("late", body: "Please fix", mine: true))
    composer.tryAgain()
    await composer.work?.value
    XCTAssertEqual(backend.posted.count, 1)
    XCTAssertEqual(composer.postedCount, 1)
  }

  func testAMatchOnAnotherVersionPageOrAuthorDoesNotCountAsPosted() async {
    let backend = FakeComments(Make.listing())
    backend.postError = lost
    let composer = composer(backend)
    composer.edit("Please fix")
    backend.whilePosting = {
      backend.listing.threads = [
        Make.thread("v", body: "Please fix", version: 2, mine: true),
        Make.thread("p", body: "Please fix", pageID: "pg_1", mine: true),
        Make.thread("a", body: "Please fix", mine: false),
        Make.thread("q", body: "Please fix", quote: "q", mine: true),
      ]
    }
    composer.send()
    await composer.work?.value
    XCTAssertEqual(composer.phase, .unconfirmed(checked: true))
    XCTAssertEqual(composer.postedCount, 0)
  }

  func testALostReplyIsMatchedByItsAuthorNotOnlyByItsText() async {
    let backend = FakeComments(Make.listing([Make.thread("t1")]))
    backend.postError = lost
    let composer = composer(backend, threadID: "t1")
    composer.edit("Agreed")
    composer.send()
    backend.listing.threads = [Make.thread("t1", replies: [Make.reply("r0", body: "Agreed", author: "someone")])]
    await composer.work?.value
    XCTAssertEqual(composer.phase, .unconfirmed(checked: true))

    backend.listing.threads = [Make.thread("t1", replies: [Make.reply("r9", body: "Agreed", author: "me")])]
    composer.tryAgain()
    await composer.work?.value
    XCTAssertEqual(backend.replied.count, 1)
    XCTAssertEqual(composer.postedCount, 1)
  }

  func testAnAppKilledWhileSendingChecksBeforeItOffersAnything() async {
    let backend = FakeComments(Make.listing([Make.thread("t9", body: "Please fix", mine: true)]))
    let scope = store.scope(for: session)
    _ = scope.save(
      CommentDraft(text: "Please fix", version: 3, attempt: CommentAttempt(body: "Please fix", known: [])),
      for: CommentDraftKey(artifactID: "a1", pageID: nil, threadID: nil))
    let composer = composer(backend)
    composer.restore()
    XCTAssertEqual(composer.phase, .checking)
    XCTAssertFalse(composer.canSend)
    await composer.work?.value
    XCTAssertEqual(backend.posted.count, 0)
    XCTAssertEqual(composer.postedCount, 1)
    XCTAssertEqual(composer.text, "")
  }

  func testTheSameArtifactOpenedAgainMidSendWaitsForTheFirstSend() async {
    let backend = FakeComments(Make.listing())
    backend.holdsPosts = true
    let first = composer(backend)
    first.edit("Please fix")
    first.send()
    while backend.hold == nil { await Task.yield() }
    let second = composer(backend)
    second.restore()
    XCTAssertEqual(second.phase, .checking)
    second.send()
    backend.hold?.resume()
    await first.work?.value
    await second.work?.value
    XCTAssertEqual(backend.posted.count, 1)
    XCTAssertEqual(second.phase, .editing)
    XCTAssertEqual(second.text, "")
  }

  func testARefusalKeepsTheDraftAndSaysWhy() async {
    let refusals: [(APIError, String)] = [
      (.server(status: 403, code: "insufficient_level", message: "x"), CommentText.closed),
      (.server(status: 404, code: "not_found", message: "x"), CommentText.targetGone),
      (.rateLimited(retryAfterSeconds: nil), CommentText.tooMany),
      (
        .server(status: 409, code: "invalid_state", message: "this artifact is in the bin"),
        "Not posted. this artifact is in the bin (409)"
      ),
      (.server(status: 409, code: "finalized", message: "final"), "Not posted. final (409)"),
    ]
    for (error, text) in refusals {
      let backend = FakeComments(Make.listing())
      backend.postError = error
      let composer = composer(backend)
      composer.edit("Please fix")
      composer.send()
      await composer.work?.value
      XCTAssertEqual(composer.message, text)
      XCTAssertEqual(composer.phase, .editing)
      XCTAssertEqual(draft?.text, "Please fix")
      XCTAssertNil(draft?.attempt)
    }
  }

  func testSigningOutMidSendLeavesNoDraftAndNothingIsSentAgain() async {
    let backend = FakeComments(Make.listing())
    backend.postError = lost
    let composer = composer(backend)
    composer.edit("Please fix")
    backend.holdsPosts = true
    composer.send()
    while backend.hold == nil { await Task.yield() }
    store.purge(origin: session.origin)
    backend.hold?.resume()
    await composer.work?.value
    composer.tryAgain()
    composer.editAgain()
    composer.edit("more")
    composer.flush()
    XCTAssertEqual(backend.posted.count, 1)
    XCTAssertNil(draft)
  }

  func testADraftBelongsToOneServerAccountPageAndThread() {
    let scope = store.scope(for: session)
    let key = CommentDraftKey(artifactID: "a1", pageID: nil, threadID: nil)
    XCTAssertTrue(scope.save(CommentDraft(text: "mine"), for: key))
    let other = AuthSession(
      origin: session.origin, token: "o", tokenID: "o", email: "bob@example.com", expiresAt: nil)
    let elsewhere = AuthSession(
      origin: "https://other.example.com", token: "t", tokenID: "tok", email: session.email, expiresAt: nil)
    XCTAssertNil(store.scope(for: other).load(key))
    XCTAssertNil(store.scope(for: elsewhere).load(key))
    XCTAssertNil(scope.load(CommentDraftKey(artifactID: "a1", pageID: "p", threadID: nil)))
    XCTAssertNil(scope.load(CommentDraftKey(artifactID: "a1", pageID: nil, threadID: "p")))
    store.purge(origin: session.origin, keeping: session)
    XCTAssertEqual(scope.load(key)?.text, "mine")
    store.purge(origin: session.origin, keeping: other)
    XCTAssertFalse(scope.save(CommentDraft(text: "late"), for: key))
    XCTAssertNil(store.scope(for: session).load(key))
  }

  func testSigningOutOfTheAppRemovesTheDraftsOfThatServer() async {
    let push = PushRegistrar(
      system: FakePushSystem(status: .authorized), makeBackend: { _ in FakePushBackend() }, store: FakePushStore(),
      environment: "sandbox", defaults: UserDefaults(suiteName: "ArtifactCommentsTests-\(UUID().uuidString)")!)
    let app = AppModel(
      push: push, reconciler: NotificationReconciler(tray: FakeTray()), accounts: FakeAccountStore(session: session),
      teardown: { _, _ in TeardownResult(confirmed: true) }, pendingUnregisters: FakePendingStore(),
      commentDrafts: store)
    let scope = app.api.flatMap { app.commentDrafts(for: $0) }
    let key = CommentDraftKey(artifactID: "a1", pageID: nil, threadID: nil)
    XCTAssertEqual(scope?.save(CommentDraft(text: "secret"), for: key), true)
    await app.signOut()
    XCTAssertEqual(scope?.isOpen, false)
    XCTAssertNil(store.scope(for: session).load(key))
    await app.teardownTask?.value
  }

  func testAStatusChangeNeedsTheHeadVersionKeepsTheListRepliesAndHandlesARefusal() async {
    let thread = Make.thread("t1", replies: [Make.reply("r1", body: "x", author: "bob")])
    let backend = FakeComments(Make.listing([thread], mayModerate: true))
    let model = ArtifactCommentsModel(
      target: Make.target(), backend: backend, drafts: store.scope(for: session), onUnauthorized: {})
    await model.reload()
    await model.change(.markAddressed, threadID: "t1")
    await model.change(.withdraw, threadID: "t1")
    XCTAssertEqual(backend.moves.count, 0)
    let head = await model.headVersion(for: "t1")
    await model.change(.markAddressed, threadID: "t1", version: head, note: " ok ")
    XCTAssertEqual(backend.moves.last?.version, 5)
    XCTAssertEqual(backend.moves.last?.note, "ok")
    XCTAssertEqual(model.thread("t1")?.replies.count, 1)

    backend.statusError = APIError.server(status: 403, code: "insufficient_level", message: nil)
    backend.listing = Make.listing([thread])
    await model.change(.dismiss, threadID: "t1")
    XCTAssertEqual(model.notices["t1"], CommentText.refused)
    XCTAssertEqual(model.thread("t1").map(model.actions), [])

    backend.readError = APIError.server(status: 404, code: "not_found", message: nil)
    await model.reload()
    XCTAssertEqual(model.phase, .unavailable)
    XCTAssertFalse(model.mayComment)
  }

  func testLimitsCountCharactersForAReplyAndBytesForADocumentComment() {
    let backend = FakeComments(Make.listing([Make.thread("t1")]))
    let reply = composer(backend, threadID: "t1")
    reply.edit(String(repeating: "é", count: 10_000))
    XCTAssertTrue(reply.canSend)
    reply.edit(String(repeating: "é", count: 10_001))
    XCTAssertTrue(reply.tooLong)
    XCTAssertFalse(reply.canSend)
    let document = composer(backend)
    document.edit(String(repeating: "é", count: 102_401))
    XCTAssertFalse(document.canSend)
  }

  func testAMentionIsTheTypedNameAtTheEndAndBecomesAChip() {
    XCTAssertEqual(MentionToken.query("Hi @Jan"), "Jan")
    XCTAssertNil(MentionToken.query("mail a@b"))
    XCTAssertNil(MentionToken.query("Hi @Jan done"))
    let composer = composer(FakeComments(Make.listing()))
    composer.edit("Hi @Ja")
    composer.addMention(CommentPerson(id: "u1", name: "Jan Novak", email: nil))
    XCTAssertEqual(composer.text, "Hi @Jan Novak ")
    XCTAssertEqual(composer.mentions.map(\.id), ["u1"])
    composer.removeMention(composer.mentions[0])
    XCTAssertEqual(composer.mentions, [])
  }
}

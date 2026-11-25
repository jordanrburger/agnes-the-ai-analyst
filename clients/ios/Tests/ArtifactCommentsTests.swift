import AgnesCore
import XCTest

@testable import AgnesPhone

final class FakeComments: CommentsBackend, @unchecked Sendable {
  var listing: CommentListing
  var everywhere: CommentListing?
  var postError: Error?
  var readError: Error?
  var statusError: Error?
  var landsDespiteError = false
  var whilePosting: (() -> Void)?
  var hold: CheckedContinuation<Void, Never>?
  var holdsPosts = false
  var people: [CommentPerson] = []
  var takesLater = true
  var holdsReads = false
  var heldRead: CheckedContinuation<Void, Never>?
  var laterError: Error?
  private(set) var asked: [String] = []
  private(set) var posted: [(target: CommentTarget, body: String, mentions: [String])] = []
  private(set) var reads = 0
  private(set) var replied: [String] = []
  private(set) var moves: [(status: CommentStatus, version: Int?, note: String?)] = []

  init(_ listing: CommentListing) { self.listing = listing }

  func comments(artifactID: String, pageID: String?) async throws -> CommentListing {
    reads += 1
    if holdsReads {
      await withCheckedContinuation { heldRead = $0 }
    }
    if let readError { throw readError }
    return listing
  }

  func allComments(artifactID: String) async throws -> CommentListing {
    if let readError { throw readError }
    return everywhere ?? listing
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
          "new\(posted.count)", body: body, version: target.version, pageID: target.pageID ?? "home",
          quote: target.anchor?.exact, mine: true, prefix: target.anchor?.prefix ?? "",
          suffix: target.anchor?.suffix ?? ""),
        at: 0)
    }
    if let postError { throw postError }
  }

  func postReply(artifactID: String, threadID: String, body: String, mentions: [String]) async throws {
    replied.append(body)
    whilePosting?()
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

  func mentionable(artifactID: String, query: String, threadID: String?) async throws -> [CommentPerson] { people }
  func commentHeadVersion(artifactID: String, pageID: String?) async throws -> Int? { 5 }
  func accountID() async throws -> String { "me" }
  func takesLaterComments(artifactID: String) async throws -> Bool {
    asked.append(artifactID)
    if let laterError { throw laterError }
    return takesLater
  }
}

enum Make {
  static func thread(
    _ id: String, body: String = "text", version: Int = 3, pageID: String? = "home", status: CommentStatus = .open,
    quote: String? = nil, mine: Bool = false, replies: [CommentReply] = [], prefix: String = "", suffix: String = ""
  ) -> CommentThread {
    CommentThread(
      id: id, pageID: pageID, pageCanonicalID: nil, version: version, quote: quote, title: nil, body: body,
      authorName: "Ann", createdAt: nil, status: status, addressedInVersion: nil, statusNote: nil,
      origin: "comment", mine: mine, stale: false, replies: replies, prefix: prefix, suffix: suffix)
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
      ready: { true }, onPosted: {}, onRefused: {}, onUnauthorized: onUnauthorized,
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
    backend.whilePosting = { XCTAssertEqual(backend.reads, 1) }
    composer.send()
    composer.send()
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
    backend.whilePosting = {
      backend.listing.threads = [Make.thread("t1", replies: [Make.reply("r0", body: "Agreed", author: "someone")])]
    }
    composer.send()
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
      CommentDraft(text: "Please fix", version: 3, attempt: CommentAttempt(body: "Please fix", version: 3, mentions: [], known: [])),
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

  func testAnIdenticalCommentPostedElsewhereBeforeTheAttemptIsNotTakenForTheLostOne() async {
    let backend = FakeComments(Make.listing())
    backend.postError = lost
    let document = composer(backend)
    document.edit("Agreed")
    backend.listing.threads = [Make.thread("web", body: "Agreed", mine: true)]
    document.send()
    await document.work?.value
    XCTAssertEqual(document.postedCount, 0)
    XCTAssertEqual(draft?.text, "Agreed")

    backend.listing.threads = [Make.thread("t1", replies: [Make.reply("web", body: "Agreed", author: "me")])]
    let reply = composer(backend, threadID: "t1")
    reply.edit("Agreed")
    reply.send()
    await reply.work?.value
    XCTAssertEqual(reply.postedCount, 0)
    XCTAssertEqual(reply.phase, .unconfirmed(checked: true))
  }

  func testNothingIsPostedWhenTheReadBeforeItFails() async {
    let backend = FakeComments(Make.listing())
    backend.readError = lost
    let composer = composer(backend)
    composer.edit("Agreed")
    composer.send()
    await composer.work?.value
    XCTAssertEqual(backend.posted.count, 0)
    XCTAssertNotNil(composer.message)
    XCTAssertEqual(draft?.text, "Agreed")
    XCTAssertNil(draft?.attempt)
  }

  func testEditingAfterAnUnknownOutcomeStillChecksBeforeItPosts() async {
    for edited in ["Please fix", "Please fix it"] {
      let backend = FakeComments(Make.listing())
      backend.postError = lost
      backend.landsDespiteError = true
      backend.whilePosting = { backend.readError = APIError.transport("offline") }
      let composer = composer(backend)
      composer.edit("Please fix")
      composer.send()
      await composer.work?.value
      XCTAssertEqual(composer.phase, .unconfirmed(checked: false))
      composer.editAgain()
      composer.edit(edited)
      composer.flush()
      XCTAssertNotNil(draft?.attempt)

      composer.send()
      await composer.work?.value
      XCTAssertEqual(backend.posted.count, 1)
      XCTAssertEqual(composer.phase, .unconfirmed(checked: false))

      backend.readError = nil
      composer.editAgain()
      composer.send()
      await composer.work?.value
      XCTAssertEqual(backend.posted.count, 1)
      if edited == "Please fix" {
        XCTAssertEqual(composer.postedCount, 1)
        XCTAssertNil(draft)
      } else {
        XCTAssertEqual(composer.text, edited)
        XCTAssertNotNil(composer.message)
        XCTAssertNil(draft?.attempt)
      }
      store.purge(origin: session.origin)
    }
  }

  func testNothingIsPostedWhenTheAttemptCannotBeSaved() async throws {
    let backend = FakeComments(Make.listing([Make.thread("t1")]))
    try Data().write(to: root)
    for threadID in [nil, "t1"] {
      let composer = composer(backend, threadID: threadID)
      composer.edit("Please fix")
      composer.send()
      await composer.work?.value
      XCTAssertNotNil(composer.message)
      XCTAssertEqual(composer.text, "Please fix")
      XCTAssertEqual(composer.phase, .editing)
    }
    XCTAssertEqual(backend.posted.count, 0)
    XCTAssertEqual(backend.replied.count, 0)
  }

  func testPostIsOffWhileThereIsNoListOrNoAccountAndSaysSoIfItIsPressedAnyway() {
    let backend = FakeComments(Make.listing())
    let unlisted = CommentComposer(
      shown: Make.target(), threadID: nil, backend: backend, drafts: store.scope(for: session), ready: { false },
      onPosted: {}, onRefused: {}, onUnauthorized: {})
    let unowned = CommentComposer(
      shown: Make.target(), threadID: nil, backend: backend, drafts: nil, ready: { true },
      onPosted: {}, onRefused: {}, onUnauthorized: {})
    let closed = composer(backend)
    store.purge(origin: session.origin)
    for composer in [unlisted, unowned, closed] {
      composer.edit("Please fix")
      XCTAssertFalse(composer.canSend)
      composer.send()
      XCTAssertNil(composer.work)
      XCTAssertNotNil(composer.message)
    }
  }

  func testTheSearchForALostCommentComparesBytesBecauseTheServerStoresThemUnchanged() async {
    let backend = FakeComments(Make.listing())
    backend.postError = lost
    let composer = composer(backend)
    composer.edit("Caf\u{E9}")
    backend.whilePosting = {
      backend.listing.threads = [Make.thread("nfd", body: "Cafe\u{301}", mine: true)]
    }
    composer.send()
    await composer.work?.value
    XCTAssertEqual(composer.postedCount, 0)
    composer.tryAgain()
    backend.whilePosting = nil
    backend.postError = nil
    await composer.work?.value
    XCTAssertEqual(backend.posted.map(\.body.unicodeScalars.count), [4, 4])
  }

  private func passage(_ backend: FakeComments, _ anchor: PassageAnchor, version: Int = 3) -> CommentComposer {
    var target = Make.target(version: version)
    target.anchor = anchor
    return composer(backend, shown: target)
  }

  private func passageModel(_ backend: FakeComments) async -> ArtifactCommentsModel {
    let model = ArtifactCommentsModel(
      target: Make.target(), backend: backend, drafts: store.scope(for: session), onUnauthorized: {})
    await model.reload()
    return model
  }

  func testAPassageCommentIsConfirmedOnlyByTheSameBodyOnTheSamePassage() async {
    let anchor = PassageAnchor(exact: "caf\u{E9}", prefix: "a ", suffix: " b")
    let backend = FakeComments(Make.listing())
    backend.postError = lost
    let composer = passage(backend, anchor)
    composer.edit("Agreed")
    backend.whilePosting = {
      backend.listing.threads = [
        Make.thread("doc", body: "Agreed", mine: true),
        Make.thread("other", body: "Agreed", quote: "tea", mine: true, prefix: "a ", suffix: " b"),
        Make.thread("context", body: "Agreed", quote: "caf\u{E9}", mine: true, prefix: "c ", suffix: " b"),
        Make.thread("bytes", body: "Agreed", quote: "cafe\u{301}", mine: true, prefix: "a ", suffix: " b"),
      ]
    }
    composer.send()
    await composer.work?.value
    XCTAssertEqual(composer.phase, .unconfirmed(checked: true))
    backend.listing.threads.append(
      Make.thread("same", body: "Agreed", quote: "caf\u{E9}", mine: true, prefix: "a ", suffix: " b"))
    composer.tryAgain()
    await composer.work?.value
    XCTAssertEqual(backend.posted.map(\.target.anchor), [anchor])
    XCTAssertEqual(composer.postedCount, 1)
  }

  func testAPassageDraftIsKeptPerQuoteFoundAgainWithoutTheSelectionAndLimitedLikeAReply() {
    let anchor = PassageAnchor(exact: "quote", prefix: "a", suffix: "b")
    let backend = FakeComments(Make.listing())
    let first = passage(backend, anchor)
    first.edit("Half written")
    first.flush()
    let scope = store.scope(for: session)
    XCTAssertEqual(scope.passages(artifactID: "a1", pageID: nil), [anchor])
    XCTAssertEqual(scope.passages(artifactID: "a1", pageID: "p"), [])
    XCTAssertNil(draft)
    let second = passage(backend, anchor, version: 5)
    second.restore()
    XCTAssertEqual(second.text, "Half written")
    XCTAssertEqual(second.target.version, 3)
    let elsewhere = passage(backend, PassageAnchor(exact: "quote", prefix: "a", suffix: "c"))
    elsewhere.restore()
    XCTAssertEqual(elsewhere.text, "")
    second.edit(String(repeating: "x", count: 10_001))
    XCTAssertTrue(second.tooLong)
    let folder = root.appendingPathComponent(CommentDraftStore.digest(session.origin))
    for case let file as URL in FileManager.default.enumerator(at: folder, includingPropertiesForKeys: nil)! {
      try? FileManager.default.setAttributes(
        [.modificationDate: Date(timeIntervalSinceNow: -CommentDraftStore.maxAge - 60)], ofItemAtPath: file.path)
    }
    XCTAssertEqual(scope.passages(artifactID: "a1", pageID: nil), [])
    first.edit("Again")
    first.flush()
    store.purge(origin: session.origin)
    XCTAssertEqual(store.scope(for: session).passages(artifactID: "a1", pageID: nil), [])
  }

  func testAQuoteTheServerDoesNotFindIsOfferedAsADocumentComment() async {
    let backend = FakeComments(Make.listing())
    let model = await passageModel(backend)
    let composer = model.composer(threadID: nil, anchor: PassageAnchor(exact: "line one\nline two"))
    composer.edit("Why @Ja")
    composer.addMention(CommentPerson(id: "u1", name: "Jan", email: nil))
    XCTAssertEqual(model.moveToDocument(composer), .busy)
    var posted: [PassageAnchor?] = []
    model.onPosted = { posted.append($0) }
    var sent: [PassageAnchor?] = []
    model.onSent = { sent.append($0) }
    backend.postError = APIError.server(status: 422, code: "anchor_not_found", message: "x")
    composer.send()
    await composer.work?.value
    XCTAssertTrue(composer.passageRefused)
    XCTAssertEqual(model.moveToDocument(composer), .merged)
    XCTAssertEqual(draft?.text, "> line one\n> line two\n\nWhy @Jan ")
    XCTAssertEqual(draft?.mentions.map(\.id), ["u1"])
    XCTAssertEqual(composer.text, "")
    XCTAssertEqual(model.unsentPassages(), [])
    XCTAssertEqual(posted.count, 0)
    backend.postError = nil
    let anchor = PassageAnchor(exact: "quote")
    let second = model.composer(threadID: nil, anchor: anchor)
    second.edit("Yes")
    second.send()
    await second.work?.value
    XCTAssertEqual(posted, [anchor])
    XCTAssertEqual(sent, [anchor])
  }

  func testJoiningDraftsThatMentionTooManyPeopleIsRefusedAndKeepsBoth() async {
    let backend = FakeComments(Make.listing())
    let model = await passageModel(backend)
    let document = model.composer(threadID: nil)
    for index in 0..<CommentLimits.mentions {
      document.edit(document.text + "@P")
      document.addMention(CommentPerson(id: "u\(index)", name: "Person\(index)", email: nil))
    }
    let passage = model.composer(threadID: nil, anchor: PassageAnchor(exact: "quote"))
    passage.edit("Why @Ja")
    passage.addMention(CommentPerson(id: "jan", name: "Jan", email: nil))
    backend.postError = APIError.server(status: 422, code: "anchor_not_found", message: "x")
    passage.send()
    await passage.work?.value
    let before = document.text
    XCTAssertEqual(document.mentions.count, CommentLimits.mentions)
    XCTAssertEqual(model.moveToDocument(passage), .tooManyMentions)
    XCTAssertEqual(document.text, before)
    XCTAssertEqual(passage.text, "Why @Jan ")
    XCTAssertEqual(passage.mentions.map(\.id), ["jan"])
    XCTAssertEqual(model.unsentPassages(), [PassageAnchor(exact: "quote")])
    document.removeMention(document.mentions[0])
    XCTAssertEqual(model.moveToDocument(passage), .merged)
    XCTAssertEqual(document.mentions.map(\.id).last, "jan")
  }

  func testJoiningDraftsNeverGivesAMentionToAnotherPersonWithTheSameName() async {
    let backend = FakeComments(Make.listing())
    let model = await passageModel(backend)
    let document = model.composer(threadID: nil)
    document.edit("Hi @Ja")
    document.addMention(CommentPerson(id: "one", name: "Jan", email: nil))
    let passage = model.composer(threadID: nil, anchor: PassageAnchor(exact: "quote"))
    passage.edit("Why @Ja")
    passage.addMention(CommentPerson(id: "two", name: "Jan", email: nil))
    backend.postError = APIError.server(status: 422, code: "anchor_not_found", message: "x")
    passage.send()
    await passage.work?.value
    XCTAssertEqual(model.moveToDocument(passage), .mentionsConflict)
    XCTAssertEqual(document.text, "Hi @Jan ")
    XCTAssertEqual(document.mentions.map(\.id), ["one"])
    XCTAssertEqual(passage.mentions.map(\.id), ["two"])
    document.edit("Hi")
    XCTAssertEqual(model.moveToDocument(passage), .merged)
    XCTAssertEqual(document.mentions.map(\.id), ["two"])
  }

  func testCommentsClosedWhileComposingKeepThePassageDraft() async {
    let backend = FakeComments(Make.listing())
    let model = await passageModel(backend)
    let anchor = PassageAnchor(exact: "quote")
    let composer = model.composer(threadID: nil, anchor: anchor)
    composer.edit("Why?")
    backend.postError = APIError.server(status: 403, code: "insufficient_level", message: nil)
    backend.listing = Make.listing(mayComment: false)
    composer.send()
    await composer.work?.value
    XCTAssertFalse(model.mayComment)
    XCTAssertEqual(composer.text, "Why?")
    XCTAssertEqual(model.unsentPassages(), [anchor])
  }

  func testALinkedCommentIsFoundByThreadOrReplyAlsoOnAnotherPage() async {
    let backend = FakeComments(
      Make.listing([Make.thread("t1", replies: [Make.reply("r1", body: "x", author: "bob")])]))
    let model = await passageModel(backend)
    let byReply = await model.thread(of: .reply("r1"))
    XCTAssertEqual(byReply?.id, "t1")
    backend.listing.threads.append(Make.thread("t2", pageID: "pg_2"))
    let moved = await model.thread(of: .thread("t2"))
    XCTAssertEqual(moved?.pageID, "pg_2")
    let gone = await model.thread(of: .thread("t9"))
    XCTAssertNil(gone)
    backend.everywhere = Make.listing([
      Make.thread("t3", pageID: "pg_2", replies: [Make.reply("r3", body: "x", author: "bob")])
    ])
    let elsewhere = await model.thread(of: .reply("r3"))
    XCTAssertEqual(elsewhere?.id, "t3")
    XCTAssertEqual(elsewhere?.pageID, "pg_2")
    let unknown = await model.thread(of: .reply("r9"))
    XCTAssertNil(unknown)
  }

  func testARefusalKeepsTheDraftAndSaysWhy() async {
    let refusals: [APIError] = [
      .server(status: 403, code: "insufficient_level", message: "x"),
      .server(status: 404, code: "not_found", message: "x"),
      .rateLimited(retryAfterSeconds: nil),
      .server(status: 409, code: "invalid_state", message: "x"),
      .server(status: 409, code: "finalized", message: "x"),
    ]
    for error in refusals {
      guard case .refused = CommentOutcome.of(error) else {
        XCTFail("\(error)")
        continue
      }
      let backend = FakeComments(Make.listing())
      backend.postError = error
      let composer = composer(backend)
      composer.edit("Please fix")
      composer.send()
      await composer.work?.value
      XCTAssertNotNil(composer.message)
      XCTAssertEqual(composer.phase, .editing)
      XCTAssertEqual(draft?.text, "Please fix")
      XCTAssertNil(draft?.attempt)
    }
  }

  func testRemovingOnlyAMentionAfterALostAnswerKeepsTheEditedDraft() async {
    let backend = FakeComments(Make.listing())
    backend.postError = lost
    backend.landsDespiteError = true
    backend.whilePosting = { backend.readError = APIError.transport("offline") }
    let composer = composer(backend)
    composer.edit("Hi @An")
    composer.addMention(CommentPerson(id: "u1", name: "Ann", email: nil))
    composer.send()
    await composer.work?.value
    XCTAssertEqual(backend.posted.map(\.mentions), [["u1"]])
    XCTAssertEqual(draft?.attempt?.mentions, ["u1"])
    composer.editAgain()
    composer.removeMention(composer.mentions[0])
    backend.readError = nil
    composer.send()
    await composer.work?.value
    XCTAssertEqual(backend.posted.count, 1)
    XCTAssertEqual(composer.postedCount, 0)
    XCTAssertNotNil(composer.message)
    XCTAssertEqual(draft?.text, "Hi @Ann ")
    XCTAssertEqual(draft?.removedMentions, ["u1"])
    XCTAssertNil(draft?.attempt)
  }

  func testARetriedCommentStillMentionsItsRecipients() async {
    let backend = FakeComments(Make.listing())
    backend.postError = lost
    let composer = composer(backend)
    composer.edit("Hi @An")
    composer.addMention(CommentPerson(id: "u1", name: "Ann", email: nil))
    composer.send()
    await composer.work?.value
    XCTAssertEqual(composer.phase, .unconfirmed(checked: true))
    backend.postError = nil
    let reopened = self.composer(backend)
    reopened.restore()
    await reopened.work?.value
    reopened.tryAgain()
    await reopened.work?.value
    XCTAssertEqual(backend.posted.map(\.mentions), [["u1"], ["u1"]])
    XCTAssertEqual(reopened.postedCount, 1)
  }

  func testOnlyPeopleStillNamedInTheTextAreMentioned() async {
    let jan = CommentPerson(id: "jan", name: "Jan", email: nil)
    let novak = CommentPerson(id: "novak", name: "Jan Novak", email: nil)
    let other = CommentPerson(id: "other", name: "Jan (jan@b.example)", email: "jan@b.example")
    let twin = CommentPerson(id: "twin", name: "Jan", email: nil)
    func ids(_ people: [CommentPerson], _ text: String) -> [String] { MentionToken.named(people, in: text).map(\.id) }
    XCTAssertEqual(ids([jan, novak], "@Jan Novak and @Jan Novak"), ["novak"])
    XCTAssertEqual(ids([jan, novak], "@Jan and @Jan Novak"), ["jan", "novak"])
    XCTAssertEqual(ids([jan, novak], "@Jan, hello"), ["jan"])
    XCTAssertEqual(ids([jan, other], "ask @Jan (jan@b.example)"), ["other"])
    XCTAssertEqual(ids([jan, twin], "@Jan and @Jan"), ["jan", "twin"])
    XCTAssertEqual(ids([jan, twin], "@Jan"), ["jan"])
    XCTAssertEqual(ids([jan], "@Janet, mail x@Jan"), [])

    let backend = FakeComments(Make.listing())
    let composer = composer(backend)
    composer.edit("@An")
    composer.addMention(CommentPerson(id: "ann", name: "Ann", email: nil))
    composer.edit("Looks good")
    XCTAssertEqual(composer.mentions, [])
    composer.send()
    await composer.work?.value
    XCTAssertEqual(backend.posted.map(\.mentions), [[]])
  }

  func testRemovingOrDeletingAMentionNeverActivatesSomeoneElse() {
    let jan = CommentPerson(id: "jan", name: "Jan", email: nil)
    let novak = CommentPerson(id: "novak", name: "Jan Novak", email: nil)
    func chosen() -> CommentComposer {
      let composer = composer(FakeComments(Make.listing()))
      composer.edit("@Ja")
      composer.addMention(jan)
      composer.edit(composer.text + "@Ja")
      composer.addMention(novak)
      XCTAssertEqual(composer.mentions.map(\.id), ["jan", "novak"])
      return composer
    }
    let deleted = chosen()
    deleted.edit("@Jan Novak")
    XCTAssertEqual(deleted.mentions.map(\.id), ["novak"])
    deleted.removeMention(novak)
    XCTAssertEqual(deleted.mentions, [])
    deleted.edit("@Jan and @Jan Novak")
    XCTAssertEqual(deleted.mentions.map(\.id), ["jan"])

    let removed = chosen()
    removed.removeMention(novak)
    XCTAssertEqual(removed.mentions.map(\.id), ["jan"])
    removed.flush()
    let restored = composer(FakeComments(Make.listing()))
    restored.restore()
    restored.edit("@Jan Novak")
    XCTAssertEqual(restored.mentions, [])
  }

  func testTypingOnNeverLosesAChosenPersonAndTheFinishedTextDecides() async {
    let backend = FakeComments(Make.listing())
    let composer = composer(backend)
    composer.edit("@An")
    composer.addMention(CommentPerson(id: "may", name: "Ann May", email: nil))
    composer.edit(composer.text + "and @An")
    composer.addMention(CommentPerson(id: "ann", name: "Ann", email: nil))
    for character in "Maybe this is ready" { composer.edit(composer.text + String(character)) }
    XCTAssertEqual(composer.text, "@Ann May and @Ann Maybe this is ready")
    XCTAssertEqual(composer.mentions.map(\.id), ["may", "ann"])
    composer.edit("Looks good")
    XCTAssertEqual(composer.mentions, [])
    composer.edit("@Ann Maybe")
    XCTAssertEqual(composer.mentions.map(\.id), ["ann"])
    composer.send()
    await composer.work?.value
    XCTAssertEqual(backend.posted.map(\.mentions), [["ann"]])
  }

  func testTwoPeopleWithOneNameStayApartAndARemovedOneCanBeChosenAgain() {
    let composer = composer(FakeComments(Make.listing()))
    for id in ["a", "b"] {
      composer.edit(composer.text + "@Ja")
      composer.addMention(CommentPerson(id: id, name: "Jan", email: nil))
    }
    XCTAssertEqual(composer.mentions.map(\.id), ["a", "b"])
    composer.removeMention(composer.mentions[0])
    XCTAssertEqual(composer.mentions.map(\.id), ["b"])
    composer.removeMention(composer.mentions[0])
    XCTAssertEqual(composer.mentions, [])
    composer.edit("@Ja")
    composer.addMention(CommentPerson(id: "a", name: "Jan", email: nil))
    XCTAssertEqual(composer.mentions.map(\.id), ["a"])
  }

  func testNoMoreThanTheMentionLimitIsEverActive() {
    let composer = composer(FakeComments(Make.listing()))
    func choose(_ number: Int) {
      composer.edit(composer.text + "@P")
      composer.addMention(CommentPerson(id: "u\(number)", name: "P\(number)x", email: nil))
    }
    for number in 1...20 { choose(number) }
    XCTAssertEqual(composer.mentions.count, 20)
    composer.edit(composer.text.replacingOccurrences(of: "@P1x ", with: ""))
    choose(21)
    composer.edit(composer.text + "@P1x ")
    XCTAssertTrue(composer.tooManyMentions)
    XCTAssertFalse(composer.canSend)
    choose(22)
    XCTAssertFalse(composer.mentions.contains { $0.id == "u22" })
    XCTAssertNotNil(composer.message)
    composer.removeMention(CommentPerson(id: "u1", name: "P1x", email: nil))
    XCTAssertEqual(composer.mentions.count, 20)
    XCTAssertTrue(composer.canSend)

    let people = (1...21).map { CommentPerson(id: "u\($0)", name: "P\($0)x", email: nil) }
    let text = people.map { "@\($0.name)" }.joined(separator: " ")
    XCTAssertTrue(
      store.scope(for: session).save(
        CommentDraft(text: text, mentions: people), for: CommentDraftKey(artifactID: "a1", pageID: nil, threadID: nil)))
    let restored = self.composer(FakeComments(Make.listing()))
    restored.restore()
    XCTAssertFalse(restored.canSend)
    restored.removeMention(people[0])
    XCTAssertTrue(restored.canSend)
  }

  func testAnExpiredDraftIsNeverLoadedAndCleanupKeepsAFreshOne() throws {
    let scope = store.scope(for: session)
    let old = CommentDraftKey(artifactID: "old", pageID: nil, threadID: nil)
    let fresh = CommentDraftKey(artifactID: "fresh", pageID: nil, threadID: nil)
    func files() -> [URL] {
      (FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil)?.allObjects as? [URL] ?? [])
        .filter { $0.pathExtension == "json" }
    }
    func age(_ file: URL) throws {
      let past = Date().addingTimeInterval(-CommentDraftStore.maxAge - 60)
      try FileManager.default.setAttributes([.modificationDate: past], ofItemAtPath: file.path)
    }
    let attempt = CommentAttempt(body: "x", version: 3, mentions: [], known: [])
    XCTAssertTrue(scope.save(CommentDraft(text: "x", attempt: attempt), for: old))
    try age(XCTUnwrap(files().first))
    XCTAssertNil(scope.load(old))
    XCTAssertEqual(files(), [])

    XCTAssertTrue(scope.save(CommentDraft(text: "x"), for: old))
    try age(XCTUnwrap(files().first))
    XCTAssertTrue(scope.save(CommentDraft(text: "y"), for: fresh))
    store.prune()
    XCTAssertEqual(files().count, 1)
    XCTAssertEqual(scope.load(fresh)?.text, "y")
  }

  func testAccountsWhoseEmailsDifferOnlyInSpellingNeverShareDrafts() {
    let key = CommentDraftKey(artifactID: "a1", pageID: nil, threadID: nil)
    for email in ["ann@example.com", "ANN@example.com"] {
      let scope = store.scope(for: session)
      XCTAssertTrue(scope.save(CommentDraft(text: "mine"), for: key))
      let other = AuthSession(origin: session.origin, token: "o", tokenID: "o", email: email, expiresAt: nil)
      XCTAssertNil(store.scope(for: other).load(key))
      store.purge(origin: session.origin, keeping: other)
      XCTAssertFalse(scope.isOpen)
      XCTAssertNil(store.scope(for: session).load(key))
    }
    let composed = AuthSession(
      origin: session.origin, token: "o", tokenID: "o", email: "\u{E9}@example.com", expiresAt: nil)
    let decomposed = AuthSession(
      origin: session.origin, token: "o", tokenID: "o", email: "e\u{301}@example.com", expiresAt: nil)
    let scope = store.scope(for: composed)
    XCTAssertTrue(scope.save(CommentDraft(text: "mine"), for: key))
    XCTAssertNil(store.scope(for: decomposed).load(key))
    store.purge(origin: session.origin, keeping: decomposed)
    XCTAssertFalse(scope.isOpen)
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
    XCTAssertNotNil(model.notices["t1"])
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

  func testAComposerShownAgainInAnotherContainerKeepsItsMentionSuggestions() async {
    let backend = FakeComments(Make.listing())
    backend.people = [CommentPerson(id: "u1", name: "Jan", email: nil)]
    let composer = composer(backend)
    composer.edit("Hi @Ja")
    for _ in 0..<200 where composer.suggestions.isEmpty { try? await Task.sleep(for: .milliseconds(10)) }
    composer.flush()
    composer.restore()
    XCTAssertEqual(composer.suggestions.map(\.id), ["u1"])
    XCTAssertEqual(composer.text, "Hi @Ja")
    XCTAssertEqual(composer.receive(quote: "Ask @someone"), .merged)
    XCTAssertEqual(composer.suggestions, [])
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

import AgnesCore
import Foundation

public enum ReaderCommentsPhase: Equatable, Sendable {
  case idle
  case loading
  case loaded
  case failed(RemoteFailure)
}

public struct ReaderCommentsTarget: Equatable, Sendable {
  public let account: AgnesAccount
  public let artifactID: String
  public let pageID: String?
  public let version: Int?
}

public struct ReaderPassageComment: Equatable, Sendable {
  public let anchor: PassageAnchor
  public let target: ReaderCommentsTarget

  public func fits(_ shown: ReaderCommentsTarget?) -> Bool {
    guard let shown, let version = target.version else { return false }
    return ReaderCommentsModel.sameDocument(target, shown) && shown.version == version
  }
}

@MainActor
public final class ReaderCommentsModel: ObservableObject {
  @Published public private(set) var target: ReaderCommentsTarget?
  @Published public private(set) var listing: RemoteCommentListing?
  @Published public private(set) var phase: ReaderCommentsPhase = .idle
  @Published public var status: RemoteCommentStatus = .open
  @Published public var draft = ""
  @Published public var replyDrafts: [String: String] = [:]
  @Published public private(set) var isPosting = false
  @Published public private(set) var postingReplyTo: String?
  @Published public private(set) var changingThread: String?
  @Published public private(set) var actionError: String?
  @Published public private(set) var revealedThreadID: String?
  @Published public private(set) var notice: String?
  @Published public private(set) var loadRevision = 0
  @Published public private(set) var passage: ReaderPassageComment?
  @Published public private(set) var placeNotes: [String: String] = [:]
  @Published public private(set) var revealRevision = 0

  public static let passageBodyLimit = 10_000

  public var clientProvider: (@MainActor () -> AgnesRESTClient?)?
  public var onRESTError: (@MainActor (Error, String) -> Void)?
  public var onPassagePosted: (@MainActor (PassageAnchor) -> Void)?

  private var generation = 0
  private var draftOwner: ReaderCommentsTarget?

  public init() {}

  public var sections: RemoteCommentSections {
    RemoteCommentSections.grouped(listing?.threads ?? [], showing: status)
  }

  public var openCount: Int { listing?.openCount ?? 0 }

  public var shownPassage: ReaderPassageComment? {
    guard let passage, passage.fits(target) else { return nil }
    return passage
  }

  public func count(_ status: RemoteCommentStatus) -> Int {
    (listing?.threads ?? []).filter { ($0.status ?? .open) == status }.count
  }

  public func show(artifactID: String, pageID: String?, version: Int?) async {
    guard let client = clientProvider?() else { return }
    let next = ReaderCommentsTarget(
      account: client.account, artifactID: artifactID, pageID: pageID, version: version)
    if !Self.sameDocument(next, target) { listing = nil }
    adopt(next)
    if let passage, !passage.fits(next) { self.passage = nil }
    target = next
    await reload()
  }

  public func startPassage(_ anchor: PassageAnchor, artifactID: String, pageID: String?, version: Int) {
    guard let client = clientProvider?() else { return }
    let owner = ReaderCommentsTarget(account: client.account, artifactID: artifactID, pageID: pageID, version: version)
    adopt(owner)
    passage = ReaderPassageComment(anchor: anchor, target: owner)
    status = .open
    actionError = nil
    notice = nil
  }

  public func quoteInDraft(_ quote: String, artifactID: String, pageID: String?, version: Int) {
    guard let client = clientProvider?() else { return }
    adopt(ReaderCommentsTarget(account: client.account, artifactID: artifactID, pageID: pageID, version: version))
    passage = nil
    let block = quote.split(whereSeparator: \.isNewline)
      .map { "> " + $0.trimmingCharacters(in: .whitespaces) }
      .joined(separator: "\n")
    let kept = draft.trimmingCharacters(in: .whitespacesAndNewlines)
    draft = kept.isEmpty ? block + "\n\n" : (draft.contains(block) ? draft : draft + "\n\n" + block)
    status = .open
    actionError = nil
    notice = nil
  }

  public func cannotReadSelection(artifactID: String, pageID: String?, version: Int) {
    guard let client = clientProvider?() else { return }
    adopt(ReaderCommentsTarget(account: client.account, artifactID: artifactID, pageID: pageID, version: version))
    notice = Vocabulary.commentsTextUnreadable
  }

  public func dropPassage() {
    passage = nil
    actionError = nil
  }

  public func focus(threadID: String) {
    guard let thread = listing?.threads.first(where: { $0.id == threadID }) else { return }
    status = thread.status ?? .open
    revealedThreadID = thread.id
    revealRevision += 1
    notice = nil
  }

  public func notePlace(_ text: String?, threadID: String) {
    placeNotes[threadID] = text
  }

  private func adopt(_ next: ReaderCommentsTarget) {
    guard !Self.sameDocument(next, draftOwner) else { return }
    draft = ""
    replyDrafts = [:]
    actionError = nil
    revealedThreadID = nil
    notice = nil
    status = .open
    passage = nil
    placeNotes = [:]
    draftOwner = next
  }

  public func reload() async {
    guard let target, let client = client(for: target) else { return }
    generation += 1
    let running = generation
    if listing == nil { phase = .loading }
    do {
      let fresh = try await client.comments(artifactID: target.artifactID, pageID: target.pageID)
      guard running == generation, self.target == target else { return }
      listing = fresh
      phase = .loaded
      loadRevision += 1
    } catch {
      guard running == generation, self.target == target, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
      if listing == nil { phase = .failed(RemoteFailure.of(error)) }
    }
  }

  public func postComment() async {
    let body = draft.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !body.isEmpty, !isPosting, let target, let version = target.version, let client = client(for: target)
    else { return }
    let passage = shownPassage
    if passage != nil, body.unicodeScalars.count > Self.passageBodyLimit {
      actionError = Vocabulary.commentsTooLong
      return
    }
    isPosting = true
    actionError = nil
    defer { isPosting = false }
    do {
      try await client.postComment(
        artifactID: target.artifactID, version: passage?.target.version ?? version, pageID: target.pageID,
        body: body, selector: passage?.anchor)
      if Self.sameDocument(draftOwner, target), draft.trimmingCharacters(in: .whitespacesAndNewlines) == body {
        draft = ""
      }
      if let passage, self.passage == passage {
        self.passage = nil
        onPassagePosted?(passage.anchor)
      }
      guard self.target == target else { return }
      status = .open
      await reload()
    } catch {
      guard self.target == target, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
      if passage != nil, case .server(422, "anchor_not_found", _) = error as? AgnesRESTError {
        actionError = Vocabulary.commentsPassageRefused
      } else {
        actionError = Vocabulary.commentsPostFailed
      }
    }
  }

  public func postReply(to threadID: String) async {
    let body = (replyDrafts[threadID] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    guard !body.isEmpty, postingReplyTo == nil, let target, let client = client(for: target) else { return }
    postingReplyTo = threadID
    actionError = nil
    defer { postingReplyTo = nil }
    do {
      try await client.postReply(artifactID: target.artifactID, threadID: threadID, body: body)
      if Self.sameDocument(draftOwner, target),
        (replyDrafts[threadID] ?? "").trimmingCharacters(in: .whitespacesAndNewlines) == body
      {
        replyDrafts[threadID] = nil
      }
      guard self.target == target else { return }
      await reload()
    } catch {
      guard self.target == target, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
      actionError = Vocabulary.commentsPostFailed
    }
  }

  public func perform(_ action: RemoteCommentAction, on thread: RemoteCommentThread) async {
    guard changingThread == nil, let target, let client = client(for: target) else { return }
    changingThread = thread.id
    actionError = nil
    defer { changingThread = nil }
    do {
      try await client.setCommentStatus(
        artifactID: target.artifactID, threadID: thread.id, status: action.status,
        addressedIn: action == .markAddressed ? target.version : nil)
      guard self.target == target else { return }
      await reload()
    } catch {
      guard self.target == target, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
      actionError = Vocabulary.commentsStatusFailed
    }
  }

  public func reveal(_ link: ArtifactCommentLink, knownPages: [String]) async -> RemoteCommentReveal? {
    guard let target, let listing, let client = client(for: target) else { return nil }
    var everywhere: [RemoteCommentThread]?
    if link != .list, RemoteCommentReveal.match(link, in: listing.threads) == nil {
      everywhere = try? await client.comments(artifactID: target.artifactID, pageID: nil, allPages: true).threads
      guard self.target == target, !Task.isCancelled else { return nil }
    }
    let found = RemoteCommentReveal.find(
      link, shown: listing.threads, everywhere: everywhere, currentPage: target.pageID, knownPages: knownPages)
    switch found {
    case .thread(let thread):
      status = thread.status ?? .open
      revealedThreadID = thread.id
      revealRevision += 1
      notice = nil
    case .missing:
      notice = Vocabulary.commentsLinkUnresolved
    case .list, .onPage:
      break
    }
    return found
  }

  public func actions(for thread: RemoteCommentThread) -> [RemoteCommentAction] {
    RemoteCommentAction.available(thread, mayModerate: listing?.mayModerate ?? false)
  }

  public nonisolated static func sameDocument(_ left: ReaderCommentsTarget?, _ right: ReaderCommentsTarget?) -> Bool {
    guard let left, let right else { return false }
    return left.account == right.account && left.artifactID == right.artifactID && left.pageID == right.pageID
  }

  public func detach() {
    generation += 1
    target = nil
    listing = nil
    phase = .idle
    placeNotes = [:]
  }

  public func invalidate() {
    generation += 1
    target = nil
    draftOwner = nil
    listing = nil
    phase = .idle
    draft = ""
    replyDrafts = [:]
    actionError = nil
    revealedThreadID = nil
    notice = nil
    status = .open
    passage = nil
    placeNotes = [:]
  }

  private func client(for target: ReaderCommentsTarget) -> AgnesRESTClient? {
    guard let client = clientProvider?(), client.account == target.account else { return nil }
    return client
  }
}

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

  public var clientProvider: (@MainActor () -> AgnesRESTClient?)?
  public var onRESTError: (@MainActor (Error, String) -> Void)?

  private var generation = 0
  private var draftOwner: ReaderCommentsTarget?

  public init() {}

  public var sections: RemoteCommentSections {
    RemoteCommentSections.grouped(listing?.threads ?? [], showing: status)
  }

  public var openCount: Int { listing?.openCount ?? 0 }

  public func count(_ status: RemoteCommentStatus) -> Int {
    (listing?.threads ?? []).filter { ($0.status ?? .open) == status }.count
  }

  public func show(artifactID: String, pageID: String?, version: Int?) async {
    guard let client = clientProvider?() else { return }
    let next = ReaderCommentsTarget(
      account: client.account, artifactID: artifactID, pageID: pageID, version: version)
    if !Self.sameDocument(next, target) { listing = nil }
    if !Self.sameDocument(next, draftOwner) {
      draft = ""
      replyDrafts = [:]
      actionError = nil
      revealedThreadID = nil
      notice = nil
      status = .open
    }
    target = next
    draftOwner = next
    await reload()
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
    isPosting = true
    actionError = nil
    defer { isPosting = false }
    do {
      try await client.postComment(artifactID: target.artifactID, version: version, pageID: target.pageID, body: body)
      if Self.sameDocument(draftOwner, target), draft.trimmingCharacters(in: .whitespacesAndNewlines) == body {
        draft = ""
      }
      guard self.target == target else { return }
      status = .open
      await reload()
    } catch {
      guard self.target == target, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
      actionError = Vocabulary.commentsPostFailed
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

  public static func sameDocument(_ left: ReaderCommentsTarget?, _ right: ReaderCommentsTarget?) -> Bool {
    guard let left, let right else { return false }
    return left.account == right.account && left.artifactID == right.artifactID && left.pageID == right.pageID
  }

  public func detach() {
    generation += 1
    target = nil
    listing = nil
    phase = .idle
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
  }

  private func client(for target: ReaderCommentsTarget) -> AgnesRESTClient? {
    guard let client = clientProvider?(), client.account == target.account else { return nil }
    return client
  }
}

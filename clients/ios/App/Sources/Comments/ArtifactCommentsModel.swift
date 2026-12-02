import AgnesCore
import Foundation
import Observation

struct CommentAsk: Equatable {
  let threadID: String
  let action: CommentAction
  var version: Int?
}

@MainActor
@Observable
final class ArtifactCommentsModel: Identifiable {
  enum Phase: Equatable {
    case loading
    case loaded
    case failed(String)
    case unavailable
  }

  let target: CommentTarget
  private(set) var listing: CommentListing?
  private(set) var phase: Phase = .loading
  private(set) var changing: String?
  private(set) var notices: [String: String] = [:]

  private(set) var saved: OfflineCommentPage?
  private(set) var waiting: [WaitingComment] = []
  private(set) var leaving: [WaitingComment] = []
  private(set) var denied = false
  private(set) var isStale = false
  private(set) var discardFailed = false
  var disconnected = false
  @ObservationIgnored private let marksShownVersion: Bool
  @ObservationIgnored private let readSaved: (@MainActor () async -> OfflineCommentPage?)?
  @ObservationIgnored private let backend: any CommentsBackend
  @ObservationIgnored private let drafts: CommentDraftScope?
  @ObservationIgnored private let onUnauthorized: () -> Void
  @ObservationIgnored var wasPosted: (SentComment) -> Bool = { _ in false }
  @ObservationIgnored var onPosted: (PassageAnchor?) -> Void = { _ in }
  @ObservationIgnored var onSent: (PassageAnchor?) -> Void = { _ in }
  var asking: CommentAsk?
  var askNote = ""
  @ObservationIgnored private var composers: [ComposerKey: CommentComposer] = [:]
  @ObservationIgnored private var generation = 0
  @ObservationIgnored private var pending: Int?
  @ObservationIgnored private var again: Int?

  init(
    target: CommentTarget, backend: any CommentsBackend, drafts: CommentDraftScope?,
    readSaved: (@MainActor () async -> OfflineCommentPage?)? = nil, marksShownVersion: Bool = false,
    onUnauthorized: @escaping () -> Void
  ) {
    self.marksShownVersion = marksShownVersion
    self.readSaved = readSaved
    self.target = target
    self.backend = backend
    self.drafts = drafts
    self.onUnauthorized = onUnauthorized
  }

  var isSaved: Bool { readSaved != nil }

  var savesForLater: Bool { isSaved || disconnected }

  var passageMarks: [PassageMark] {
    let sent = waitingMarks
    guard var shown = listing else { return phase == .unavailable ? [] : sent }
    shown.threads.removeAll { !mayPlace($0) }
    return sent + shown.passageMarks
  }

  func mayPlace(_ thread: CommentThread) -> Bool { !marksShownVersion || thread.version == target.version }

  private var waitingMarks: [PassageMark] {
    let gone = leaving.filter { left in !waiting.contains { $0.id == left.id } }
    return (waiting + gone).compactMap { comment in
      guard let anchor = comment.anchor, isMarked(comment), !isListed(comment) else { return nil }
      return PassageMark(id: comment.markID, anchor: anchor, open: true, isWaiting: true)
    }
  }

  private func isMarked(_ comment: WaitingComment) -> Bool {
    comment.isSent && comment.place.threadID == nil && isHere(comment) && comment.version == target.version
  }

  private func isListed(_ comment: WaitingComment) -> Bool {
    var about = target
    about.anchor = comment.anchor
    return (listing?.threads ?? []).contains {
      $0.status == .open && about.matches($0) && CommentDelivery.identical($0.body, comment.text)
    }
  }

  func waiting(markID: String) -> WaitingComment? { waiting.first { $0.markID == markID && isMarked($0) } }

  func path(markID: String) -> [CommentRoute]? {
    if let comment = waiting(markID: markID) { return [open(comment)] }
    return leaving.contains { $0.markID == markID } ? [] : nil
  }

  func readWaiting() {
    let found = (drafts?.waiting ?? []).filter { $0.place.artifactID == target.artifactID }
    guard found != waiting else { return }
    leave(waiting.filter { old in
      !found.contains { $0.id == old.id && $0.queuedAt == old.queuedAt } && old.sending.map(wasPosted) == true
    })
    waiting = found
  }

  private func leave(_ posted: [WaitingComment]) {
    leaving += posted.filter { comment in isMarked(comment) && !leaving.contains { $0.sending == comment.sending } }
  }

  private func listed(_ posted: [WaitingComment]) {
    leaving.removeAll { posted.contains($0) || isListed($0) }
  }

  func isHere(_ comment: WaitingComment) -> Bool { comment.place.pageID == target.pageID }

  func isWaiting(anchor: PassageAnchor) -> Bool { waiting.contains { $0.anchor == anchor && isHere($0) } }

  func outboxChanged() {
    readWaiting()
    for composer in composers.values { composer.sync() }
  }

  func open(_ comment: WaitingComment) -> CommentRoute {
    let composer = composer(threadID: comment.place.threadID, anchor: comment.anchor)
    composer.restore()
    return comment.route
  }

  func discard(_ comment: WaitingComment) {
    guard let drafts, drafts.sending(comment.key) == nil else { return }
    discardFailed = !drafts.discard(comment.key)
    if !discardFailed, isHere(comment) {
      composers[ComposerKey(threadID: comment.place.threadID, anchor: comment.anchor)]?.forget()
    }
    readWaiting()
  }

  var mayComment: Bool { listing?.mayComment ?? false }

  func thread(_ id: String) -> CommentThread? { listing?.threads.first { $0.id == id } }

  func actions(_ thread: CommentThread) -> [CommentAction] {
    isSaved ? [] : CommentAction.available(thread, mayModerate: listing?.mayModerate ?? false)
  }

  private struct ComposerKey: Hashable {
    let threadID: String?
    let anchor: PassageAnchor?
  }

  func unsentPassages() -> [PassageAnchor] {
    drafts?.passages(artifactID: target.artifactID, pageID: target.pageID) ?? []
  }

  func threads(on selection: PassageSelection) -> [CommentThread] {
    (listing?.threads ?? []).filter {
      $0.status == .open && ($0.anchor == selection.anchor || selection.threadIDs.contains($0.id))
    }
  }

  func moveToDocument(_ composer: CommentComposer) -> CommentMerge {
    composer.sync()
    guard composer.mayMoveToDocument, let anchor = composer.shown.anchor else { return .busy }
    let outcome = self.composer(threadID: nil).receive(quote: anchor.exact, from: composer)
    if outcome == .merged { composer.discard() }
    return outcome
  }

  func thread(of link: CommentLink) async -> CommentThread? {
    if let id = listing?.threadID(for: link) { return thread(id) }
    if isSaved { return nil }
    do {
      switch link {
      case .list: return nil
      case .thread(let id): return try await backend.comment(artifactID: target.artifactID, threadID: id)
      case .reply:
        let everywhere = try await backend.allComments(artifactID: target.artifactID)
        let id = everywhere.threadID(for: link)
        return everywhere.threads.first { $0.id == id }
      }
    } catch APIError.unauthorized {
      onUnauthorized()
      return nil
    } catch {
      return nil
    }
  }

  func composer(threadID: String?, anchor: PassageAnchor? = nil) -> CommentComposer {
    let key = ComposerKey(threadID: threadID, anchor: anchor)
    if let composer = composers[key] { return composer }
    var target = target
    target.anchor = anchor
    let composer = CommentComposer(
      shown: target, threadID: threadID, backend: backend, drafts: drafts,
      ready: { [weak self] in self?.listing != nil },
      later: { [weak self] in self?.savesForLater ?? false },
      onPosted: { [weak self] in
        if threadID == nil {
          self?.leavePosted(anchor)
          self?.onPosted(anchor)
          if self?.composers[key]?.hasText == false { self?.onSent(anchor) }
        }
        await self?.reload()
      },
      onRefused: { [weak self] in await self?.reload() },
      onUnauthorized: onUnauthorized)
    composers[key] = composer
    return composer
  }

  private func leavePosted(_ anchor: PassageAnchor?) {
    guard let anchor else { return }
    leave(waiting.filter { $0.anchor == anchor && isHere($0) })
    waiting.removeAll { $0.anchor == anchor && isHere($0) }
  }

  func flushDrafts() {
    for composer in composers.values { composer.flush() }
  }

  func reload() async {
    generation += 1
    let current = generation
    readWaiting()
    let posted = leaving
    if listing == nil { phase = .loading }
    if let readSaved {
      let found = await readSaved()
      guard current == generation else { return }
      saved = found
      listing = found?.listing ?? CommentListing(threads: [], seesEveryone: true, mayComment: true, mayModerate: false)
      listed([])
      phase = .loaded
      return
    }
    pending = current
    defer { if pending == current { pending = nil } }
    do {
      let fresh = try await backend.comments(artifactID: target.artifactID, pageID: target.pageID)
      guard current == generation else { return }
      listing = fresh
      listed(posted)
      denied = false
      isStale = false
      phase = .loaded
    } catch {
      guard current == generation, !Task.isCancelled else { return }
      let failure = error as? APIError ?? .transport(error.localizedDescription)
      switch failure {
      case .unauthorized: onUnauthorized()
      case .server(403, let code, _), .server(404, let code, _):
        listing = nil
        phase = .unavailable
        denied = code != nil
      case .requiresPostgres:
        listing = nil
        phase = .unavailable
      default:
        isStale = true
        if again == current {
          again = nil
          return await reload()
        }
        phase = .failed(failure.isServerAway ? failure.userMessage : "\(CommentText.loadFailed) \(failure.userMessage)")
      }
    }
  }

  func serverReturned() async {
    guard !isSaved else { return }
    if let pending {
      again = pending
    } else if isStale {
      await reload()
    }
  }

  func refresh(threadID: String) async {
    guard !isSaved else { return await reload() }
    let current = generation
    do {
      var fresh = try await backend.comment(artifactID: target.artifactID, threadID: threadID)
      guard current == generation, let index = listing?.threads.firstIndex(where: { $0.id == threadID }) else { return }
      fresh.stale = listing?.threads[index].stale ?? fresh.stale
      listing?.threads[index] = fresh
    } catch APIError.unauthorized {
      onUnauthorized()
    } catch APIError.server(404, _, _) {
      guard current == generation else { return }
      listing?.threads.removeAll { $0.id == threadID }
    } catch {
      return
    }
  }

  func headVersion(for threadID: String) async -> Int? {
    guard changing == nil else { return nil }
    changing = threadID
    defer { changing = nil }
    notices[threadID] = nil
    do {
      if let head = try await backend.commentHeadVersion(artifactID: target.artifactID, pageID: target.pageID) {
        return head
      }
    } catch APIError.unauthorized {
      onUnauthorized()
      return nil
    } catch {
      notices[threadID] = CommentText.noVersion
      return nil
    }
    notices[threadID] = CommentText.noVersion
    return nil
  }

  func change(_ action: CommentAction, threadID: String, version: Int? = nil, note: String = "") async {
    guard changing == nil, let thread = thread(threadID), actions(thread).contains(action),
      action != .markAddressed || version != nil
    else { return }
    changing = threadID
    notices[threadID] = nil
    defer { changing = nil }
    let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
    let bounded = String(String.UnicodeScalarView(trimmed.unicodeScalars.prefix(CommentLimits.noteCharacters)))
    do {
      try await backend.setCommentStatus(
        artifactID: target.artifactID, threadID: threadID, status: action.result,
        addressedIn: action == .markAddressed ? version : nil,
        note: bounded.isEmpty || action == .reopen ? nil : bounded)
      await reload()
    } catch APIError.unauthorized {
      onUnauthorized()
    } catch {
      await reload()
      if CommentOutcome.of(error) == .unknown, self.thread(threadID)?.status == action.result { return }
      if case APIError.server(403, _, _) = error {
        notices[threadID] = CommentText.refused
      } else {
        notices[threadID] = (error as? APIError)?.userMessage ?? APIError.invalidResponse.userMessage
      }
    }
  }
}

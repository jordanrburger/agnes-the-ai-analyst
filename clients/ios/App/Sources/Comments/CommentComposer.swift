import AgnesCore
import Foundation
import Observation

protocol CommentsBackend: Sendable {
  func comments(artifactID: String, pageID: String?) async throws -> CommentListing
  func comment(artifactID: String, threadID: String) async throws -> CommentThread
  func postComment(_ target: CommentTarget, body: String, mentions: [String]) async throws
  func postReply(artifactID: String, threadID: String, body: String, mentions: [String]) async throws
  func setCommentStatus(
    artifactID: String, threadID: String, status: CommentStatus, addressedIn: Int?, note: String?
  ) async throws
  func mentionable(artifactID: String, query: String, threadID: String?) async throws -> [CommentPerson]
  func commentHeadVersion(artifactID: String, pageID: String?) async throws -> Int?
  func accountID() async throws -> String
}

enum CommentOutcome: Equatable {
  case unauthorized
  case unknown
  case refused(String)

  static func of(_ error: Error) -> CommentOutcome {
    guard let error = error as? APIError else { return .unknown }
    switch error {
    case .unauthorized: return .unauthorized
    case .transport, .invalidResponse, .chatDisabled, .pushNotEnabled: return .unknown
    case .rateLimited: return .refused(CommentText.tooMany)
    case .server(let status, _, _) where status >= 500 || status == 408 || status < 400: return .unknown
    case .server(403, _, _): return .refused(CommentText.closed)
    case .server(404, _, _): return .refused(CommentText.targetGone)
    default: return .refused("\(CommentText.notPostedPrefix) \(error.userMessage)")
    }
  }
}

@MainActor
@Observable
final class CommentComposer {
  enum Phase: Equatable {
    case editing
    case sending
    case checking
    case unconfirmed(checked: Bool)
  }

  let shown: CommentTarget
  let threadID: String?
  private(set) var target: CommentTarget
  private(set) var text = ""
  private(set) var mentions: [CommentPerson] = []
  private(set) var phase: Phase = .editing
  private(set) var message: String?
  private(set) var draftFailed = false
  private(set) var postedCount = 0
  private(set) var suggestions: [CommentPerson] = []

  @ObservationIgnored private let backend: any CommentsBackend
  @ObservationIgnored private let drafts: CommentDraftScope?
  @ObservationIgnored private let known: () -> CommentListing?
  @ObservationIgnored private let onPosted: () async -> Void
  @ObservationIgnored private let onRefused: () async -> Void
  @ObservationIgnored private let onUnauthorized: () -> Void
  @ObservationIgnored private let checkDelays: [Duration]
  @ObservationIgnored private var attempt: CommentAttempt?
  @ObservationIgnored private var saving: Task<Void, Never>?
  @ObservationIgnored private var searching: Task<Void, Never>?
  @ObservationIgnored private(set) var work: Task<Void, Never>?

  init(
    shown: CommentTarget, threadID: String?, backend: any CommentsBackend, drafts: CommentDraftScope?,
    known: @escaping () -> CommentListing?, onPosted: @escaping () async -> Void,
    onRefused: @escaping () async -> Void, onUnauthorized: @escaping () -> Void,
    checkDelays: [Duration] = [.zero, .seconds(2), .seconds(5)]
  ) {
    self.shown = shown
    self.threadID = threadID
    target = shown
    self.backend = backend
    self.drafts = drafts
    self.known = known
    self.onPosted = onPosted
    self.onRefused = onRefused
    self.onUnauthorized = onUnauthorized
    self.checkDelays = checkDelays
  }

  private var key: CommentDraftKey {
    CommentDraftKey(artifactID: shown.artifactID, pageID: shown.pageID, threadID: threadID)
  }

  private var body: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

  var hasText: Bool { !body.isEmpty }

  var tooLong: Bool {
    threadID == nil
      ? body.utf8.count > CommentLimits.documentBytes
      : body.unicodeScalars.count > CommentLimits.replyCharacters
  }

  var canSend: Bool { phase == .editing && hasText && !tooLong }

  func edit(_ value: String) {
    guard phase == .editing, value != text else { return }
    text = value
    message = nil
    scheduleSave()
    suggest()
  }

  func flush() {
    if saving != nil { persist() }
  }

  func useShownVersion() {
    guard phase == .editing else { return }
    target.version = shown.version
    message = nil
    persist()
  }

  func restore() {
    guard phase == .editing, saving == nil, !draftFailed, work == nil, let drafts else { return }
    guard let other = drafts.sending(key) else { return adopt(drafts.load(key)) }
    phase = .checking
    work = Task {
      await other.value
      self.work = nil
      self.phase = .editing
      self.adopt(drafts.load(self.key))
    }
  }

  private func adopt(_ draft: CommentDraft?) {
    text = draft?.text ?? ""
    mentions = draft?.mentions ?? []
    target.version = draft?.version ?? shown.version
    attempt = draft?.attempt
    suggestions = []
    guard let attempt else { return }
    phase = .checking
    start { await self.check(attempt, delays: [.zero]) }
  }

  func send() {
    guard canSend, let drafts, drafts.isOpen, drafts.sending(key) == nil, let listing = known() else { return }
    cancelSuggestions()
    message = nil
    let attempt = CommentAttempt(body: body, known: matching(body, in: listing))
    self.attempt = attempt
    persist()
    phase = .sending
    start { await self.post(attempt) }
  }

  func tryAgain() {
    guard case .unconfirmed = phase, let drafts, drafts.isOpen, drafts.sending(key) == nil, let attempt else { return }
    phase = .checking
    start {
      switch await self.find(attempt) {
      case .some(true): await self.finish()
      case .some(false) where drafts.isOpen:
        self.phase = .sending
        await self.post(attempt)
      default: self.phase = .unconfirmed(checked: false)
      }
    }
  }

  func editAgain() {
    guard case .unconfirmed = phase else { return }
    attempt = nil
    phase = .editing
    persist()
  }

  func addMention(_ person: CommentPerson) {
    guard phase == .editing, MentionToken.query(text) != nil else { return }
    if let chosen = mentions.first(where: { $0.id == person.id }) {
      text = MentionToken.completing(text, with: chosen.name)
    } else {
      guard mentions.count < CommentLimits.mentions else { return }
      let taken = mentions.contains { $0.name == person.name }
      let label = taken ? person.email.map { "\(person.name) (\($0))" } ?? person.name : person.name
      text = MentionToken.completing(text, with: label)
      mentions.append(CommentPerson(id: person.id, name: label, email: person.email))
    }
    cancelSuggestions()
    persist()
  }

  func removeMention(_ person: CommentPerson) {
    guard phase == .editing else { return }
    mentions.removeAll { $0.id == person.id }
    persist()
  }

  func startMention() {
    edit(text.isEmpty || text.last?.isWhitespace == true ? text + "@" : text + " @")
  }

  private func start(_ operation: @escaping @MainActor () async -> Void) {
    let task = Task {
      await operation()
      self.drafts?.track(nil, for: self.key)
      self.work = nil
    }
    work = task
    drafts?.track(task, for: key)
  }

  private func post(_ attempt: CommentAttempt) async {
    do {
      let people = mentions.map(\.id)
      if let threadID {
        try await backend.postReply(
          artifactID: target.artifactID, threadID: threadID, body: attempt.body, mentions: people)
      } else {
        try await backend.postComment(target, body: attempt.body, mentions: people)
      }
      await finish()
    } catch {
      switch CommentOutcome.of(error) {
      case .unknown:
        await check(attempt, delays: checkDelays)
      case .unauthorized:
        reopen(message: nil)
        onUnauthorized()
      case .refused(let text):
        reopen(message: text)
        await onRefused()
      }
    }
  }

  private func reopen(message: String?) {
    attempt = nil
    phase = .editing
    self.message = message
    persist()
  }

  private func check(_ attempt: CommentAttempt, delays: [Duration]) async {
    phase = .checking
    var answered = false
    for delay in delays {
      if delay > .zero { try? await Task.sleep(for: delay) }
      guard drafts?.isOpen == true else { break }
      let found = await find(attempt)
      if found == true { return await finish() }
      answered = found != nil
    }
    phase = .unconfirmed(checked: answered)
  }

  private func find(_ attempt: CommentAttempt) async -> Bool? {
    do {
      let found: [String]
      if let threadID {
        let account = try await backend.accountID()
        let thread = try await backend.comment(artifactID: target.artifactID, threadID: threadID)
        found = thread.replies.filter { $0.body == attempt.body && $0.authorID == account }.map(\.id)
      } else {
        let listing = try await backend.comments(artifactID: target.artifactID, pageID: target.pageID)
        found = matching(attempt.body, in: listing)
      }
      return found.contains { !attempt.known.contains($0) }
    } catch {
      if CommentOutcome.of(error) == .unauthorized { onUnauthorized() }
      return nil
    }
  }

  private func matching(_ body: String, in listing: CommentListing) -> [String] {
    guard let threadID else {
      return listing.threads.filter { target.matches($0) && $0.body == body }.map(\.id)
    }
    let thread = listing.threads.first { $0.id == threadID }
    return (thread?.replies ?? []).filter { $0.body == body }.map(\.id)
  }

  private func finish() async {
    cancelSuggestions()
    saving?.cancel()
    saving = nil
    attempt = nil
    text = ""
    mentions = []
    message = nil
    target.version = shown.version
    drafts?.remove(key)
    draftFailed = false
    phase = .editing
    postedCount += 1
    await onPosted()
  }

  private func scheduleSave() {
    saving?.cancel()
    saving = Task {
      try? await Task.sleep(for: .milliseconds(400))
      guard !Task.isCancelled else { return }
      self.persist()
    }
  }

  private func persist() {
    saving?.cancel()
    saving = nil
    guard let drafts, drafts.isOpen else { return }
    if text.isEmpty, mentions.isEmpty, attempt == nil {
      drafts.remove(key)
      draftFailed = false
      return
    }
    let draft = CommentDraft(
      text: text, mentions: mentions, version: threadID == nil ? target.version : nil, attempt: attempt)
    draftFailed = !drafts.save(draft, for: key)
  }

  private func cancelSuggestions() {
    searching?.cancel()
    searching = nil
    suggestions = []
  }

  private func suggest() {
    searching?.cancel()
    guard let query = MentionToken.query(text) else {
      suggestions = []
      return
    }
    searching = Task {
      try? await Task.sleep(for: .milliseconds(200))
      guard !Task.isCancelled else { return }
      do {
        let people = try await self.backend.mentionable(
          artifactID: self.target.artifactID, query: query, threadID: self.threadID)
        guard !Task.isCancelled, MentionToken.query(self.text) == query else { return }
        self.suggestions = people
      } catch {
        guard !Task.isCancelled else { return }
        self.suggestions = []
        if CommentOutcome.of(error) == .unauthorized { self.onUnauthorized() }
      }
    }
  }
}

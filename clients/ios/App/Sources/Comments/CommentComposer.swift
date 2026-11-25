import AgnesCore
import Foundation
import Observation

protocol CommentsBackend: Sendable {
  func comments(artifactID: String, pageID: String?) async throws -> CommentListing
  func allComments(artifactID: String) async throws -> CommentListing
  func comment(artifactID: String, threadID: String) async throws -> CommentThread
  func postComment(_ target: CommentTarget, body: String, mentions: [String]) async throws
  func postReply(artifactID: String, threadID: String, body: String, mentions: [String]) async throws
  func setCommentStatus(
    artifactID: String, threadID: String, status: CommentStatus, addressedIn: Int?, note: String?
  ) async throws
  func mentionable(artifactID: String, query: String, threadID: String?) async throws -> [CommentPerson]
  func commentHeadVersion(artifactID: String, pageID: String?) async throws -> Int?
  func accountID() async throws -> String
  func takesLaterComments(artifactID: String) async throws -> Bool
}

enum CommentOutcome: Equatable {
  case unauthorized
  case unknown
  case notSent
  case refused(String)

  static func of(_ error: Error) -> CommentOutcome {
    if error is CommentNotSent { return .notSent }
    guard let error = error as? APIError else { return .unknown }
    switch error {
    case .unauthorized: return .unauthorized
    case .transport, .invalidResponse, .chatDisabled, .pushNotEnabled: return .unknown
    case .rateLimited: return .refused(CommentText.tooMany)
    case .server(let status, _, _) where status >= 500 || status == 408 || status < 400: return .unknown
    case .server(403, _, _): return .refused(CommentText.closed)
    case .server(404, _, _): return .refused(CommentText.targetGone)
    case .server(422, "anchor_not_found", _): return .refused(CommentText.passageRefused)
    default: return .refused("\(CommentText.notPostedPrefix) \(error.userMessage)")
    }
  }
}

enum CommentMerge: Equatable {
  case merged
  case busy
  case tooManyMentions
  case mentionsConflict
  case otherVersion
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
  @ObservationIgnored private let ready: () -> Bool
  @ObservationIgnored private let later: () -> Bool
  private var keptForLater = false
  private var queueing: CommentQueueing?
  @ObservationIgnored private var seen: Int?
  @ObservationIgnored private var kept: CommentQueueing.State?
  @ObservationIgnored private let now: () -> Date
  private(set) var savedCount = 0
  var passageGone = false
  @ObservationIgnored private let onPosted: () async -> Void
  @ObservationIgnored private let onRefused: () async -> Void
  @ObservationIgnored private let onUnauthorized: () -> Void
  @ObservationIgnored private let checkDelays: [Duration]
  @ObservationIgnored private var chosen: [CommentPerson] = []
  @ObservationIgnored private var removed: Set<String> = []
  @ObservationIgnored private var attempt: CommentAttempt?
  @ObservationIgnored private var saving: Task<Void, Never>?
  @ObservationIgnored private var searching: Task<Void, Never>?
  private(set) var work: Task<Void, Never>?

  init(
    shown: CommentTarget, threadID: String?, backend: any CommentsBackend, drafts: CommentDraftScope?,
    ready: @escaping () -> Bool, later: @escaping () -> Bool = { false }, onPosted: @escaping () async -> Void,
    onRefused: @escaping () async -> Void, onUnauthorized: @escaping () -> Void,
    checkDelays: [Duration] = [.zero, .seconds(2), .seconds(5)], now: @escaping () -> Date = Date.init
  ) {
    self.now = now
    self.shown = shown
    self.threadID = threadID
    target = shown
    self.backend = backend
    self.drafts = drafts
    self.ready = ready
    self.later = later
    self.onPosted = onPosted
    self.onRefused = onRefused
    self.onUnauthorized = onUnauthorized
    self.checkDelays = checkDelays
    seen = drafts?.revision(key)
  }

  private var key: CommentDraftKey {
    CommentDraftKey(artifactID: shown.artifactID, pageID: shown.pageID, threadID: threadID, anchor: shown.anchor)
  }

  private var body: String { text.trimmingCharacters(in: .whitespacesAndNewlines) }

  var hasText: Bool { !body.isEmpty }

  var tooLong: Bool {
    threadID == nil && shown.anchor == nil
      ? body.utf8.count > CommentLimits.documentBytes
      : body.unicodeScalars.count > CommentLimits.replyCharacters
  }

  var tooManyMentions: Bool { mentions.count > CommentLimits.mentions }

  var savesForLater: Bool { later() }

  var canSave: Bool { phase == .editing && hasText && !tooLong && !tooManyMentions && drafts?.isOpen == true }

  var isQueued: Bool { queueing?.state == .queued }

  var mayHaveBeenSent: Bool { attempt != nil }

  var turn: Int { drafts?.turn ?? 0 }

  private var isBehind: Bool { drafts.map { $0.revision(key) != seen } ?? false }

  private var isTaken: Bool { work == nil && drafts?.sending(key) != nil }

  func sendLater() {
    guard savesForLater, canSave, !isQueued else { return }
    guard !isBehind, !isTaken else { return sync() }
    cancelSuggestions()
    message = nil
    let before = queueing
    let previous = keptForLater
    queueing =
      attempt == nil
      ? CommentQueueing(queuedAt: before?.queuedAt ?? now())
      : before?.moved(to: .held)
    guard persist() else {
      queueing = before
      keptForLater = previous
      message = CommentText.notQueued
      return
    }
    savedCount += 1
    if isQueued { drafts?.queued() }
  }

  func sync() {
    guard isBehind || isTaken, work == nil else { return }
    saving?.cancel()
    saving = nil
    draftFailed = false
    phase = .editing
    restore()
  }

  func forget() {
    guard work == nil else { return }
    saving?.cancel()
    saving = nil
    cancelSuggestions()
    draftFailed = false
    phase = .editing
    adopt(nil)
  }

  private func hold() {
    guard let queueing, queueing.state != .held else { return }
    self.queueing = queueing.moved(to: .held)
  }

  var canSend: Bool {
    !savesForLater && phase == .editing && hasText && !tooLong && !tooManyMentions && work == nil && drafts?.isOpen == true
      && drafts?.sending(key) == nil && ready()
  }

  func edit(_ value: String) {
    guard phase == .editing, value != text else { return }
    guard !isBehind, !isTaken else { return sync() }
    let wasQueued = isQueued
    text = value
    readMentions()
    message = nil
    hold()
    if wasQueued { persist() } else { scheduleSave() }
    suggest()
  }

  func flush() {
    if saving != nil { persist() }
  }

  private var mayChange: Bool {
    guard isBehind || isTaken, work == nil else { return true }
    sync()
    return false
  }

  func useShownVersion() {
    guard phase == .editing, mayChange else { return }
    target.version = shown.version
    message = nil
    hold()
    persist()
  }

  func restore() {
    guard phase == .editing, saving == nil, !draftFailed, work == nil, let drafts else { return }
    guard let other = drafts.sending(key) else {
      let draft = drafts.load(key)
      seen = drafts.revision(key)
      if draft == current { return }
      return adopt(draft)
    }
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
    keptForLater = draft?.later ?? false
    queueing = draft?.queueing
    kept = queueing?.state
    seen = drafts?.revision(key)
    message = queueing?.state == .refused ? queueing?.reason : nil
    chosen = draft?.mentions ?? []
    removed = Set(draft?.removedMentions ?? [])
    readMentions()
    target.version = draft?.version ?? shown.version
    attempt = draft?.attempt
    suggestions = []
    guard let attempt else { return }
    guard !savesForLater else {
      phase = .unconfirmed(checked: false)
      return
    }
    phase = .checking
    start { await self.check(attempt, delays: [.zero]) }
  }

  func send() {
    guard phase == .editing, hasText, !tooLong, !savesForLater else { return }
    guard canSend else {
      message = CommentText.cannotPost
      return
    }
    guard !isBehind else { return sync() }
    flush()
    cancelSuggestions()
    message = nil
    if let attempt {
      phase = .checking
      start { await self.resume(attempt) }
    } else {
      phase = .sending
      start { await self.submit() }
    }
  }

  func tryAgain() {
    guard !savesForLater, case .unconfirmed = phase, let drafts, drafts.isOpen, drafts.sending(key) == nil, let attempt else { return }
    guard !isBehind else { return sync() }
    phase = .checking
    start { await self.resume(attempt) }
  }

  func editAgain() {
    guard case .unconfirmed = phase, mayChange else { return }
    phase = .editing
    guard queueing != nil else { return }
    hold()
    persist()
  }

  private func submit() async {
    phase = .sending
    let body = body
    let people = mentions.map(\.id)
    do {
      let known = try await matches(body, version: target.version, author: nil)
      let fresh = CommentAttempt(body: body, version: target.version, mentions: people, known: known)
      let previous = attempt
      attempt = fresh
      queueing = queueing?.moved(to: .unconfirmed)
      guard persist() else {
        reopen(keeping: previous, message: CommentText.notSavedNotPosted)
        return
      }
      await post(fresh, refusedKeeps: nil)
    } catch {
      switch CommentOutcome.of(error) {
      case .unknown, .notSent:
        reopen(keeping: attempt, message: CommentText.unreachableNotPosted)
      case .unauthorized:
        reopen(keeping: attempt, message: nil)
        onUnauthorized()
      case .refused(let text):
        reopen(keeping: attempt, message: text, refused: true)
        await onRefused()
      }
    }
  }

  private func resume(_ earlier: CommentAttempt) async {
    switch await find(earlier) {
    case .some(true):
      await landed(earlier)
    case .some(false) where drafts?.isOpen == true:
      guard isSame(earlier) else { return await submit() }
      attempt = earlier
      queueing = queueing?.moved(to: .unconfirmed)
      guard persist() else {
        reopen(keeping: earlier, message: CommentText.notSavedNotPosted)
        return
      }
      phase = .sending
      await post(earlier, refusedKeeps: earlier)
    default:
      phase = .unconfirmed(checked: false)
    }
  }

  private func isSame(_ earlier: CommentAttempt) -> Bool {
    CommentDelivery.identical(body, earlier.body) && Set(mentions.map(\.id)) == Set(earlier.mentions)
      && (threadID != nil || earlier.version == target.version)
  }

  private func landed(_ earlier: CommentAttempt) async {
    if isSame(earlier) { return await finish() }
    reopen(keeping: nil, message: CommentText.earlierPosted)
    await onPosted()
  }

  func addMention(_ person: CommentPerson) {
    guard phase == .editing, mayChange, MentionToken.query(text) != nil else { return }
    if mentions.count >= CommentLimits.mentions, !mentions.contains(where: { $0.id == person.id }) {
      message = CommentText.tooManyMentions
      return
    }
    let known = chosen.first { $0.id == person.id }
    let label = known?.name ?? unusedLabel(for: person)
    if known == nil { chosen.append(CommentPerson(id: person.id, name: label, email: person.email)) }
    removed.remove(person.id)
    text = MentionToken.completing(text, with: label)
    readMentions()
    hold()
    cancelSuggestions()
    persist()
  }

  func removeMention(_ person: CommentPerson) {
    guard phase == .editing, mayChange else { return }
    removed.insert(person.id)
    readMentions()
    hold()
    persist()
  }

  private func unusedLabel(for person: CommentPerson) -> String {
    let taken = Set(chosen.map(\.name))
    guard taken.contains(person.name) else { return person.name }
    let base = person.email.map { "\(person.name) (\($0))" } ?? person.name
    var label = base
    var number = 2
    while taken.contains(label) {
      label = "\(base) (\(number))"
      number += 1
    }
    return label
  }

  private func readMentions() {
    mentions = MentionToken.named(chosen, in: text).filter { !removed.contains($0.id) }
  }

  var passageRefused: Bool { phase == .editing && message == CommentText.passageRefused }

  var mayMoveToDocument: Bool { passageRefused || (passageGone && phase == .editing && attempt == nil) }

  func receive(quote: String, from other: CommentComposer? = nil) -> CommentMerge {
    sync()
    restore()
    guard phase == .editing else { return .busy }
    if hasText, let other, other.target.version != target.version { return .otherVersion }
    let added = other?.text ?? ""
    let lines = quote.split(whereSeparator: \.isNewline).map { "> " + $0.trimmingCharacters(in: .whitespaces) }
    let block = ([lines.joined(separator: "\n"), added].filter { !$0.isEmpty }).joined(separator: "\n\n")
    let separate = text.contains(block) ? "" : hasText ? "\n\n" + block : block + (added.isEmpty ? "\n\n" : "")
    let merged = (hasText ? text : separate.isEmpty ? text : "") + separate
    let kept = MentionToken.named(chosen, in: text)
    let incoming = other.map { MentionToken.named($0.chosen, in: $0.text) } ?? []
    let joined = kept + incoming.filter { !kept.contains($0) }
    let recipients = Set((mentions + (other?.mentions ?? [])).map(\.id))
    guard recipients.count <= CommentLimits.mentions else { return .tooManyMentions }
    let silent = removed.union(other?.removed ?? []).subtracting(recipients)
    guard Set(joined.map(\.id)).count == joined.count, Set(joined.map(\.name)).count == joined.count,
      Set(MentionToken.named(joined, in: merged).map(\.id)).subtracting(silent) == recipients
    else { return .mentionsConflict }
    cancelSuggestions()
    if !hasText, let other { target.version = other.target.version }
    if other?.keptForLater == true || other?.queueing != nil { keptForLater = true }
    hold()
    text = merged
    chosen = joined
    removed = silent
    readMentions()
    return persist() ? .merged : .busy
  }

  func discard() {
    guard phase == .editing, !isTaken else { return }
    guard !isBehind else { return sync() }
    cancelSuggestions()
    text = ""
    mentions = []
    chosen = []
    removed = []
    message = nil
    attempt = nil
    keptForLater = false
    queueing = nil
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

  private func post(_ attempt: CommentAttempt, refusedKeeps kept: CommentAttempt?) async {
    do {
      try await delivery.post(attempt)
      await finish()
    } catch {
      switch CommentOutcome.of(error) {
      case .unknown:
        await check(attempt, delays: checkDelays)
      case .notSent:
        reopen(keeping: kept, message: CommentText.unreachableNotPosted)
      case .unauthorized:
        reopen(keeping: kept, message: nil)
        onUnauthorized()
      case .refused(let text):
        reopen(keeping: kept, message: text, refused: true)
        await onRefused()
      }
    }
  }

  private func reopen(keeping kept: CommentAttempt?, message: String?, refused: Bool = false) {
    attempt = kept
    queueing = queueing?.moved(to: refused ? .refused : .held, reason: refused ? message : nil)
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
      if found == true { return await landed(attempt) }
      answered = found != nil
    }
    phase = .unconfirmed(checked: answered)
  }

  private func find(_ attempt: CommentAttempt) async -> Bool? {
    do {
      return try await delivery.find(attempt)
    } catch {
      if CommentOutcome.of(error) == .unauthorized { onUnauthorized() }
      return nil
    }
  }

  private func matches(_ body: String, version: Int, author: String?) async throws -> [String] {
    try await delivery.matches(body, version: version, author: author)
  }

  private var delivery: CommentDelivery { CommentDelivery(backend: backend, target: target, threadID: threadID) }

  private func finish() async {
    cancelSuggestions()
    saving?.cancel()
    saving = nil
    attempt = nil
    text = ""
    mentions = []
    chosen = []
    removed = []
    message = nil
    target.version = shown.version
    keptForLater = false
    queueing = nil
    drafts?.remove(key)
    seen = drafts?.revision(key)
    kept = nil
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

  @discardableResult
  private func persist() -> Bool {
    saving?.cancel()
    saving = nil
    guard let drafts, drafts.isOpen else { return false }
    guard !isBehind, !isTaken else {
      draftFailed = true
      return false
    }
    if !hasText { keptForLater = false } else if savesForLater { keptForLater = true }
    if !hasText, attempt == nil { queueing = nil }
    draftFailed =
      text.isEmpty && attempt == nil ? !drafts.remove(key) : !drafts.save(current, for: key)
    drafts.block(draftFailed, key)
    seen = drafts.revision(key)
    if !draftFailed, kept != queueing?.state {
      kept = queueing?.state
      drafts.shownChanged()
    }
    return !draftFailed
  }

  private var current: CommentDraft {
    CommentDraft(
      text: text, mentions: chosen, removedMentions: removed.sorted(),
      version: threadID == nil ? target.version : nil, attempt: attempt,
      passage: shown.anchor.map {
        PassageDraft(artifactID: shown.artifactID, pageID: shown.pageID, anchor: $0)
      },
      place: CommentPlace(artifactID: shown.artifactID, pageID: shown.pageID, threadID: threadID),
      later: keptForLater ? true : nil, queueing: queueing,
      title: shown.artifactTitle.isEmpty ? nil : shown.artifactTitle)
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

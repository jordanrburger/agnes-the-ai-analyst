import AgnesCore
import Foundation
import Observation

struct CommentQueueing: Codable, Equatable, Sendable {
  enum State: String, Codable, Sendable {
    case queued
    case held
    case unconfirmed
    case refused
  }

  let queuedAt: Date
  var state: State = .queued
  var reason: String?
  var nextTry: Date?
  var tries = 0

  func moved(to state: State, reason: String? = nil) -> CommentQueueing {
    CommentQueueing(queuedAt: queuedAt, state: state, reason: reason)
  }

  func again(at date: Date, reason: String? = nil) -> CommentQueueing {
    var next = self
    next.reason = reason
    next.nextTry = date
    next.tries = tries + 1
    return next
  }
}

enum CommentBackoff {
  static let longest: TimeInterval = 60 * 60

  static func pause(_ tries: Int, first: TimeInterval) -> TimeInterval {
    min(first * pow(2, Double(min(max(tries, 0), 12))), longest)
  }
}

struct CommentNotSent: Error {}

struct CommentDelivery {
  let backend: any CommentsBackend
  let target: CommentTarget
  let threadID: String?

  func post(_ attempt: CommentAttempt) async throws {
    if let threadID {
      try await backend.postReply(
        artifactID: target.artifactID, threadID: threadID, body: attempt.body, mentions: attempt.mentions)
    } else {
      try await backend.postComment(target, body: attempt.body, mentions: attempt.mentions)
    }
  }

  func find(_ attempt: CommentAttempt) async throws -> Bool {
    let author = threadID == nil ? nil : try await backend.accountID()
    let found = try await matches(attempt.body, version: attempt.version, author: author, mentions: attempt.mentions)
    return found.contains { !attempt.known.contains($0) }
  }

  func matches(
    _ body: String, version: Int, author: String?, mentions: [String]? = nil
  ) async throws -> [String] {
    func agrees(_ carried: [String]?) -> Bool {
      guard let carried, let mentions else { return true }
      return Set(carried) == Set(mentions)
    }
    if let threadID {
      let thread = try await backend.comment(artifactID: target.artifactID, threadID: threadID)
      return thread.replies
        .filter { Self.identical($0.body, body) && (author == nil || $0.authorID == author) && agrees($0.mentions) }
        .map(\.id)
    }
    var about = target
    about.version = version
    let listing = try await backend.comments(artifactID: about.artifactID, pageID: about.pageID)
    return listing.threads.filter { about.matches($0) && Self.identical($0.body, body) && agrees($0.mentions) }.map(\.id)
  }

  static func identical(_ left: String, _ right: String) -> Bool {
    left.utf8.elementsEqual(right.utf8)
  }
}

struct QueuedComment {
  let key: CommentDraftKey
  let draft: CommentDraft
  let queueing: CommentQueueing
  let due: Date

  static func schedule(_ drafts: [CommentDraft], now: Date) -> [QueuedComment] {
    let queued = drafts.compactMap { draft -> (WaitingComment, CommentDraft, CommentQueueing)? in
      guard let waiting = WaitingComment(draft), let queueing = draft.queueing,
        queueing.state == .queued || queueing.state == .unconfirmed
      else { return nil }
      return (waiting, draft, queueing)
    }
    .sorted { WaitingComment.comesFirst($0.0, $1.0) }
    var gates: [String: Date] = [:]
    return queued.map { waiting, draft, queueing in
      var due = queueing.nextTry ?? .distantPast
      if due.timeIntervalSince(now) > CommentBackoff.longest { due = .distantPast }
      if queueing.state == .queued, draft.attempt == nil {
        due = max(due, gates[waiting.place.artifactID] ?? .distantPast)
        gates[waiting.place.artifactID] = due
      }
      return QueuedComment(key: waiting.key, draft: draft, queueing: queueing, due: due)
    }
  }
}

@MainActor
@Observable
final class CommentOutbox {
  static let restAfterNoConnection: TimeInterval = 15
  static let firstPause: TimeInterval = 60

  struct Posted: Equatable {
    let origin: String
    let artifactID: String
    let count: Int
  }

  private enum Outcome {
    case next
    case stop
  }

  private struct Rest {
    var until: Date
    var tries: Int
  }

  private(set) var posted: Posted?
  @ObservationIgnored private(set) var sent: Set<SentComment> = []

  @ObservationIgnored var accounts: () -> [Account] = { [] }
  @ObservationIgnored var mayRun: () -> Bool = { false }
  @ObservationIgnored var onUnauthorized: (Account) -> Void = { _ in }
  @ObservationIgnored var onPosted: (Account, String) -> Void = { _, _ in }
  @ObservationIgnored var onFinished: (_ posted: Int, _ refused: Int) -> Void = { _, _ in }

  @ObservationIgnored private let drafts: CommentDraftStore
  @ObservationIgnored private let backend: (Account) -> (any CommentsBackend)?
  @ObservationIgnored private let now: () -> Date
  @ObservationIgnored private let sleep: (TimeInterval) async -> Void
  @ObservationIgnored private let checkDelays: [TimeInterval]
  @ObservationIgnored private var rests: [String: Rest] = [:]
  @ObservationIgnored private var timer: Task<Void, Never>?
  @ObservationIgnored private var again = false
  @ObservationIgnored private var counts = (posted: 0, refused: 0)
  @ObservationIgnored private(set) var running: Task<Void, Never>?

  init(
    drafts: CommentDraftStore, backend: @escaping (Account) -> (any CommentsBackend)?,
    now: @escaping () -> Date = Date.init,
    sleep: @escaping (TimeInterval) async -> Void = { try? await Task.sleep(for: .seconds($0)) },
    checkDelays: [TimeInterval] = [0, 2, 5]
  ) {
    self.drafts = drafts
    self.backend = backend
    self.now = now
    self.sleep = sleep
    self.checkDelays = checkDelays
    drafts.onQueued = { [weak self] in self?.wake() }
  }

  func reconnected() {
    rests = [:]
    wake()
  }

  func wake() {
    guard mayRun() else { return }
    guard running == nil else {
      again = true
      return
    }
    timer?.cancel()
    timer = nil
    running = Task {
      repeat {
        self.again = false
        for account in self.accounts() { await self.drain(account) }
      } while self.again && self.mayRun()
      self.running = nil
      let finished = self.counts
      self.counts = (0, 0)
      if finished.posted + finished.refused > 0 { self.onFinished(finished.posted, finished.refused) }
      self.arm()
    }
  }

  private func arm() {
    guard mayRun() else { return }
    let now = now()
    let next = accounts().flatMap { account in
      drafts.scope(for: account.session).schedule(now: now).map {
        max($0.due, rests[account.origin]?.until ?? .distantPast)
      }
    }.min()
    guard let next else { return }
    let pause = max(next.timeIntervalSince(now), 5)
    let sleep = sleep
    timer = Task { [weak self] in
      await sleep(pause)
      guard !Task.isCancelled else { return }
      self?.wake()
    }
  }

  private func isCurrent(_ account: Account) -> Bool { accounts().contains(account) }

  private func drain(_ account: Account) async {
    let scope = drafts.scope(for: account.session)
    var tried: Set<String> = []
    while mayRun(), isCurrent(account), scope.isOpen, let backend = backend(account) {
      let now = now()
      if let rest = rests[account.origin], rest.until > now { return }
      guard let next = scope.schedule(now: now).first(where: { $0.due <= now && !tried.contains($0.key.name) })
      else { return }
      tried.insert(next.key.name)
      var outcome = Outcome.stop
      let claimed = scope.claim(next) {
        outcome = await self.deliver(next, account: account, scope: scope, backend: backend)
      }
      guard let claimed else { continue }
      await claimed.value
      guard outcome == .next else { return }
    }
  }

  private func deliver(
    _ queued: QueuedComment, account: Account, scope: CommentDraftScope, backend: any CommentsBackend
  ) async -> Outcome {
    let key = queued.key
    let target = CommentTarget(
      artifactID: key.artifactID, artifactTitle: "", pageID: key.pageID, pageTitle: "",
      version: queued.draft.version ?? 0, anchor: key.anchor)
    let delivery = CommentDelivery(backend: backend, target: target, threadID: key.threadID)
    func mayGoOn() -> Bool { mayRun() && isCurrent(account) && scope.isOpen }
    func settle(_ draft: CommentDraft, _ queueing: CommentQueueing) {
      var settled = draft
      settled.queueing = queueing
      if !scope.save(settled, for: key) { rest(account) }
    }
    func refuse(_ draft: CommentDraft, _ reason: String) {
      settle(draft, queued.queueing.moved(to: .refused, reason: reason))
      counts.refused += 1
    }
    func landed(_ draft: CommentDraft) -> Outcome {
      rests[account.origin] = nil
      guard scope.remove(key) else {
        let pause = CommentBackoff.pause(queued.queueing.tries, first: Self.firstPause)
        settle(draft, queued.queueing.moved(to: .unconfirmed).again(at: now().addingTimeInterval(pause)))
        return .stop
      }
      guard isCurrent(account) else { return .stop }
      sent.insert(SentComment(name: key.name, queuedAt: queued.queueing.queuedAt))
      counts.posted += 1
      posted = Posted(origin: account.origin, artifactID: key.artifactID, count: (posted?.count ?? 0) + 1)
      onPosted(account, key.artifactID)
      return .next
    }
    func look(for draft: CommentDraft, _ attempt: CommentAttempt, delays: [TimeInterval]) async -> Outcome {
      var answered = false
      for delay in delays {
        if delay > 0 { await sleep(delay) }
        guard mayGoOn() else { return .stop }
        do {
          if try await delivery.find(attempt) { return landed(draft) }
          answered = true
        } catch APIError.unauthorized {
          if isCurrent(account) { onUnauthorized(account) }
          return .stop
        } catch APIError.rateLimited(let seconds) {
          let pause = CommentBackoff.pause(queued.queueing.tries, first: Self.firstPause)
          let wait = min(max(pause, TimeInterval(seconds ?? 0)), CommentBackoff.longest)
          var waiting = draft.queueing ?? queued.queueing
          waiting.state = .unconfirmed
          settle(draft, waiting.again(at: now().addingTimeInterval(wait)))
          return .next
        } catch {
          guard case .refused(let reason) = CommentOutcome.of(error) else { continue }
          let prefix = CommentText.notPostedPrefix
          let plain = reason.hasPrefix(prefix) ? String(reason.dropFirst(prefix.count)) : reason
          settle(draft, queued.queueing.moved(to: .refused, reason: plain.trimmingCharacters(in: .whitespaces)))
          return .next
        }
      }
      guard answered else {
        rest(account)
        return .stop
      }
      let pause = CommentBackoff.pause(queued.queueing.tries, first: Self.firstPause)
      var unconfirmed = draft.queueing ?? queued.queueing
      unconfirmed.state = .unconfirmed
      settle(draft, unconfirmed.again(at: now().addingTimeInterval(pause)))
      return .next
    }

    var draft = queued.draft
    if let attempt = draft.attempt { return await look(for: draft, attempt, delays: [0]) }
    guard key.threadID != nil || draft.version != nil else {
      refuse(draft, CommentText.cannotPost)
      return .next
    }
    let body = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
    var known: [String] = []
    do {
      guard try await backend.takesLaterComments(artifactID: key.artifactID) else {
        refuse(draft, CommentText.laterOff)
        return .next
      }
      known = try await delivery.matches(body, version: target.version, author: nil)
    } catch {
      return failed(error, draft, queued, account, settle: settle, refuse: refuse)
    }
    guard mayGoOn(), scope.load(key) == draft else { return .stop }
    let attempt = CommentAttempt(
      body: body, version: target.version, mentions: draft.recipients.map(\.id), known: known)
    let unsent = draft
    draft.attempt = attempt
    draft.queueing = queued.queueing.moved(to: .unconfirmed)
    guard scope.save(draft, for: key) else {
      rest(account)
      return .stop
    }
    do {
      try await delivery.post(attempt)
      return landed(draft)
    } catch {
      if !(error is CommentNotSent), CommentOutcome.of(error) == .unknown {
        return await look(for: draft, attempt, delays: checkDelays)
      }
      return failed(error, unsent, queued, account, settle: settle, refuse: refuse)
    }
  }

  private func failed(
    _ error: Error, _ draft: CommentDraft, _ queued: QueuedComment, _ account: Account,
    settle: (CommentDraft, CommentQueueing) -> Void, refuse: (CommentDraft, String) -> Void
  ) -> Outcome {
    let pause = CommentBackoff.pause(queued.queueing.tries, first: Self.firstPause)
    if case APIError.rateLimited(let seconds) = error {
      let wait = min(max(pause, TimeInterval(seconds ?? 0)), CommentBackoff.longest)
      settle(draft, queued.queueing.again(at: now().addingTimeInterval(wait), reason: CommentText.tooManyLater))
      return .next
    }
    if case APIError.server(let status, _, _) = error, status >= 500 || status == 408 {
      settle(draft, queued.queueing.again(at: now().addingTimeInterval(pause)))
      return .stop
    }
    switch CommentOutcome.of(error) {
    case .unauthorized:
      settle(draft, queued.queueing)
      if isCurrent(account) { onUnauthorized(account) }
      return .stop
    case .unknown, .notSent:
      settle(draft, queued.queueing)
      rest(account)
      return .stop
    case .refused(let reason):
      refuse(draft, reason)
      return .next
    }
  }

  private func rest(_ account: Account) {
    let tries = rests[account.origin]?.tries ?? 0
    let pause = CommentBackoff.pause(tries, first: Self.restAfterNoConnection)
    rests[account.origin] = Rest(until: now().addingTimeInterval(pause), tries: tries + 1)
  }
}

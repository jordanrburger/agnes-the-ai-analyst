import AgnesCore
import CryptoKit
import Foundation
import Observation

struct CommentAttempt: Codable, Equatable, Sendable {
  let body: String
  let version: Int
  let mentions: [String]
  let known: [String]
}

struct CommentDraft: Codable, Equatable, Sendable {
  var text: String
  var mentions: [CommentPerson] = []
  var removedMentions: [String]?
  var version: Int?
  var attempt: CommentAttempt?
  var passage: PassageDraft?
  var place: CommentPlace?
  var later: Bool?
  var queueing: CommentQueueing?
  var title: String?

  var recipients: [CommentPerson] {
    let removed = Set(removedMentions ?? [])
    return MentionToken.named(mentions, in: text).filter { !removed.contains($0.id) }
  }
}

struct CommentPlace: Codable, Hashable, Sendable {
  let artifactID: String
  let pageID: String?
  let threadID: String?
}

struct WaitingComment: Identifiable, Hashable, Sendable {
  let place: CommentPlace
  let anchor: PassageAnchor?
  let text: String
  var title: String?
  var queuedAt: Date?
  var version: Int?
  var isSent = false
  var state: State = .notSent

  enum State: Hashable, Sendable {
    case notSent
    case queued(String?)
    case sending
    case unconfirmed(String?)
    case refused(String)
  }

  var mayHaveBeenSent: Bool {
    if case .unconfirmed = state { return true }
    return false
  }

  static func comesFirst(_ left: WaitingComment, _ right: WaitingComment) -> Bool {
    let (one, two) = (left.queuedAt ?? .distantFuture, right.queuedAt ?? .distantFuture)
    return one == two ? left.id < right.id : one < two
  }

  var key: CommentDraftKey {
    CommentDraftKey(artifactID: place.artifactID, pageID: place.pageID, threadID: place.threadID, anchor: anchor)
  }

  var id: String { key.name }

  var markID: String { Self.markPrefix + id }

  static let markPrefix = "waiting/"

  var sending: SentComment? { queuedAt.map { SentComment(name: id, queuedAt: $0) } }

  var route: CommentRoute {
    if let threadID = place.threadID { return .thread(threadID) }
    return anchor.map { .passage(PassageSelection(anchor: $0)) } ?? .compose
  }

  init?(_ draft: CommentDraft) {
    let text = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard draft.later == true || draft.queueing != nil, let place = draft.place, !text.isEmpty else { return nil }
    self.place = place
    anchor = draft.passage?.anchor
    self.text = text
    title = draft.title
    queuedAt = draft.queueing?.queuedAt
    version = draft.version
    isSent = draft.queueing.map { $0.state != .held } ?? false
    if draft.attempt != nil { state = .unconfirmed(draft.queueing?.reason) }
    guard draft.attempt == nil, let queueing = draft.queueing else { return }
    switch queueing.state {
    case .queued: state = .queued(queueing.reason)
    case .unconfirmed: state = .unconfirmed(queueing.reason)
    case .refused: state = .refused(queueing.reason ?? CommentText.cannotPost)
    case .held: state = .notSent
    }
  }
}

struct SentComment: Hashable, Sendable {
  let name: String
  let queuedAt: Date
}

struct PassageDraft: Codable, Equatable, Sendable {
  let artifactID: String
  let pageID: String?
  let anchor: PassageAnchor
}

struct CommentDraftKey: Hashable, Sendable {
  let artifactID: String
  let pageID: String?
  let threadID: String?
  var anchor: PassageAnchor? = nil

  var name: String {
    let passage = anchor.map { [$0.exact, $0.prefix, $0.suffix] } ?? []
    let parts = ([artifactID, pageID ?? "", threadID ?? ""] + passage).map { "\($0.utf8.count):\($0)" }
    return CommentDraftStore.digest(parts.joined())
  }
}

@MainActor
@Observable
final class CommentDraftStore {
  nonisolated static let maxAge: TimeInterval = 30 * 24 * 60 * 60

  private(set) var turn = 0
  @ObservationIgnored var onQueued: () -> Void = {}
  @ObservationIgnored private let root: URL
  @ObservationIgnored private var closings: [String: Int] = [:]
  @ObservationIgnored private var accounts: [String: Set<String>] = [:]
  @ObservationIgnored private var sends: [String: Task<Void, Never>] = [:]
  @ObservationIgnored private var revisions: [String: Int] = [:]
  @ObservationIgnored private var blocked: Set<String> = []

  init(root: URL? = nil) {
    self.root =
      root
      ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
      .appendingPathComponent("comment-drafts", isDirectory: true)
  }

  nonisolated static func digest(_ value: String) -> String {
    SHA256.hash(data: Data(value.utf8)).map { String(format: "%02x", $0) }.joined()
  }

  nonisolated static func owner(of session: AuthSession) -> String {
    digest(session.email.isEmpty ? "token:\(session.tokenID)" : "email:\(session.email)")
  }

  nonisolated static func path(_ origin: String, _ owner: String) -> String {
    "\(digest(origin))/\(owner)"
  }

  func scope(for session: AuthSession) -> CommentDraftScope {
    let owner = Self.owner(of: session)
    accounts[session.origin, default: []].insert(owner)
    let path = Self.path(session.origin, owner)
    return CommentDraftScope(store: self, path: path, closing: closings[path, default: 0])
  }

  func purge(origin: String, keeping session: AuthSession? = nil) {
    let kept = session.map(Self.owner)
    for owner in accounts[origin] ?? [] where owner != kept {
      closings[Self.path(origin, owner), default: 0] += 1
    }
    let folder = root.appendingPathComponent(Self.digest(origin), isDirectory: true)
    let entries = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
    for entry in entries where entry.lastPathComponent != kept {
      try? FileManager.default.removeItem(at: entry)
    }
  }

  func prune(now: Date = Date()) {
    guard let files = FileManager.default.enumerator(at: root, includingPropertiesForKeys: nil) else { return }
    for case let file as URL in files { dropIfExpired(file, now: now) }
  }

  @discardableResult
  fileprivate func dropIfExpired(_ file: URL, now: Date) -> Bool {
    guard let attributes = try? FileManager.default.attributesOfItem(atPath: file.path),
      attributes[.type] as? FileAttributeType == .typeRegular, let changed = attributes[.modificationDate] as? Date,
      now.timeIntervalSince(changed) > Self.maxAge, let data = try? Data(contentsOf: file),
      (try? JSONDecoder().decode(CommentDraft.self, from: data))?.queueing == nil
    else { return false }
    try? FileManager.default.removeItem(at: file)
    return true
  }

  fileprivate func isOpen(_ path: String, _ closing: Int) -> Bool {
    closings[path, default: 0] == closing
  }

  fileprivate func file(_ path: String, _ key: CommentDraftKey) -> URL {
    root.appendingPathComponent(path, isDirectory: true).appendingPathComponent(key.name + ".json")
  }

  fileprivate func drafts(_ path: String) -> [CommentDraft] {
    let folder = root.appendingPathComponent(path, isDirectory: true)
    let files = (try? FileManager.default.contentsOfDirectory(at: folder, includingPropertiesForKeys: nil)) ?? []
    return files.filter { !dropIfExpired($0, now: Date()) }.compactMap { file in
      (try? Data(contentsOf: file)).flatMap { try? JSONDecoder().decode(CommentDraft.self, from: $0) }
    }
  }

  fileprivate func write(_ data: Data, to file: URL) -> Bool {
    do {
      try FileManager.default.createDirectory(
        at: file.deletingLastPathComponent(), withIntermediateDirectories: true,
        attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
      var folder = root
      var values = URLResourceValues()
      values.isExcludedFromBackup = true
      try folder.setResourceValues(values)
      try data.write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
      return true
    } catch {
      return false
    }
  }

  fileprivate func send(_ id: String) -> Task<Void, Never>? { sends[id] }

  fileprivate func setSend(_ task: Task<Void, Never>?, _ id: String) { sends[id] = task }

  fileprivate func revision(_ id: String) -> Int { revisions[id, default: 0] }

  fileprivate func draftChanged(_ id: String) { revisions[id, default: 0] += 1 }

  fileprivate func shownChanged() { turn += 1 }

  fileprivate func claimChanged(_ id: String) {
    draftChanged(id)
    turn += 1
  }

  fileprivate func isBlocked(_ id: String) -> Bool { blocked.contains(id) }

  fileprivate func setBlocked(_ on: Bool, _ id: String) {
    if on { blocked.insert(id) } else { blocked.remove(id) }
  }
}

@MainActor
struct CommentDraftScope {
  fileprivate let store: CommentDraftStore
  fileprivate let path: String
  fileprivate let closing: Int

  var isOpen: Bool { store.isOpen(path, closing) }

  func load(_ key: CommentDraftKey, now: Date = Date()) -> CommentDraft? {
    let file = store.file(path, key)
    guard isOpen, !store.dropIfExpired(file, now: now), let data = try? Data(contentsOf: file) else { return nil }
    return try? JSONDecoder().decode(CommentDraft.self, from: data)
  }

  func save(_ draft: CommentDraft, for key: CommentDraftKey) -> Bool {
    guard isOpen, let data = try? JSONEncoder().encode(draft) else { return false }
    guard store.write(data, to: store.file(path, key)) else { return false }
    store.draftChanged(id(key))
    return true
  }

  func passages(artifactID: String, pageID: String?) -> [PassageAnchor] {
    guard isOpen else { return [] }
    return store.drafts(path).filter { WaitingComment($0) == nil }.compactMap(\.passage)
      .filter { $0.artifactID == artifactID && $0.pageID == pageID }.map(\.anchor)
  }

  var waiting: [WaitingComment] {
    guard isOpen else { return [] }
    return store.drafts(path).compactMap { draft in
      guard var waiting = WaitingComment(draft) else { return nil }
      if sending(waiting.key) != nil { waiting.state = .sending }
      return waiting
    }
    .sorted(by: WaitingComment.comesFirst)
  }

  func schedule(now: Date) -> [QueuedComment] {
    guard isOpen else { return [] }
    return QueuedComment.schedule(store.drafts(path), now: now).filter {
      sending($0.key) == nil && !store.isBlocked(id($0.key))
    }
  }

  func claim(_ queued: QueuedComment, work: @escaping @MainActor () async -> Void) -> Task<Void, Never>? {
    let key = queued.key
    guard isOpen, sending(key) == nil, !store.isBlocked(id(key)), load(key) == queued.draft else { return nil }
    let task = Task {
      await work()
      track(nil, for: key)
      store.claimChanged(id(key))
    }
    track(task, for: key)
    store.claimChanged(id(key))
    return task
  }

  func revision(_ key: CommentDraftKey) -> Int { store.revision(id(key)) }

  var turn: Int { store.turn }

  func block(_ on: Bool, _ key: CommentDraftKey) { store.setBlocked(on, id(key)) }

  func queued() { store.onQueued() }

  func shownChanged() { store.shownChanged() }

  @discardableResult
  func remove(_ key: CommentDraftKey) -> Bool {
    let file = store.file(path, key)
    guard isOpen else { return true }
    do {
      if FileManager.default.fileExists(atPath: file.path) { try FileManager.default.removeItem(at: file) }
      store.draftChanged(id(key))
      return true
    } catch {
      return false
    }
  }

  func discard(_ key: CommentDraftKey) -> Bool {
    guard sending(key) == nil else { return false }
    let removed = remove(key)
    block(!removed, key)
    store.claimChanged(id(key))
    return removed
  }

  private func id(_ key: CommentDraftKey) -> String { path + "/" + key.name }

  func sending(_ key: CommentDraftKey) -> Task<Void, Never>? { store.send(id(key)) }

  func track(_ task: Task<Void, Never>?, for key: CommentDraftKey) { store.setSend(task, id(key)) }
}

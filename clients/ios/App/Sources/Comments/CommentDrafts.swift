import CryptoKit
import Foundation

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

  var key: CommentDraftKey {
    CommentDraftKey(artifactID: place.artifactID, pageID: place.pageID, threadID: place.threadID, anchor: anchor)
  }

  var id: String { key.name }

  var route: CommentRoute {
    if let threadID = place.threadID { return .thread(threadID) }
    return anchor.map { .passage(PassageSelection(anchor: $0)) } ?? .compose
  }

  init?(_ draft: CommentDraft) {
    let text = draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard draft.later == true, let place = draft.place, !text.isEmpty else { return nil }
    self.place = place
    anchor = draft.passage?.anchor
    self.text = text
  }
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
final class CommentDraftStore {
  nonisolated static let maxAge: TimeInterval = 30 * 24 * 60 * 60

  private let root: URL
  private var closings: [String: Int] = [:]
  private var accounts: [String: Set<String>] = [:]
  private var sends: [String: Task<Void, Never>] = [:]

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
      now.timeIntervalSince(changed) > Self.maxAge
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
    return files.filter { !dropIfExpired($0, now: Date()) }.prefix(500).compactMap { file in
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
    return store.write(data, to: store.file(path, key))
  }

  func passages(artifactID: String, pageID: String?) -> [PassageAnchor] {
    guard isOpen else { return [] }
    return store.drafts(path).filter { WaitingComment($0) == nil }.compactMap(\.passage)
      .filter { $0.artifactID == artifactID && $0.pageID == pageID }.map(\.anchor)
  }

  var waiting: [WaitingComment] {
    guard isOpen else { return [] }
    return store.drafts(path).compactMap(WaitingComment.init).sorted { $0.id < $1.id }
  }

  func remove(_ key: CommentDraftKey) {
    guard isOpen else { return }
    try? FileManager.default.removeItem(at: store.file(path, key))
  }

  func sending(_ key: CommentDraftKey) -> Task<Void, Never>? { store.send(path + "/" + key.name) }

  func track(_ task: Task<Void, Never>?, for key: CommentDraftKey) { store.setSend(task, path + "/" + key.name) }
}

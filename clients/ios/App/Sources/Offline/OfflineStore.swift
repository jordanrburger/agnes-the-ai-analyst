import CryptoKit
import Foundation

enum OfflineKind: String, Codable, Sendable {
  case manual
  case automatic
}

enum OfflineGap: String, Codable, CaseIterable, Sendable {
  case resource
  case media
  case attachment
  case size
  case page
  case script
  case unchecked
}

struct OfflineEntry: Codable, Equatable, Sendable {
  let path: String
  let sha256: String
  let type: String
  let size: Int
}

struct OfflineDocument: Codable, Equatable, Sendable {
  let pageID: String?
  let title: String
  let version: Int
  let html: OfflineEntry
  let resources: [OfflineEntry]
  let gaps: [OfflineGap: Int]

  var entries: [OfflineEntry] { [html] + resources }
}

struct OfflineManifest: Codable, Equatable, Sendable {
  static let currentSchema = 1

  var schema = Self.currentSchema
  let copyID: String
  var kind: OfflineKind
  let facts: OfflineFacts
  let readerOrigin: String
  let savedAt: Date
  var checkedAt: Date
  let documents: [OfflineDocument]
  let gaps: [OfflineGap: Int]

  var artifactID: String { facts.artifactID }

  var allGaps: [OfflineGap: Int] {
    documents.map(\.gaps).reduce(gaps) { $0.merging($1, uniquingKeysWith: +) }
  }

  var isPartial: Bool { !allGaps.isEmpty }

  var blobs: Set<String> { Set(documents.flatMap { $0.entries.map(\.sha256) }) }

  var size: Int {
    Dictionary(documents.flatMap { $0.entries.map { ($0.sha256, $0.size) } }, uniquingKeysWith: { first, _ in first })
      .values.reduce(0, +)
  }

  func document(pageID: String?) -> OfflineDocument? { documents.first { $0.pageID == pageID } }
}

enum OfflineAccess: Equatable, Sendable {
  case open
  case unchecked
  case expired
  case clock
  case overdue

  static let lockAfter: TimeInterval = 7 * 24 * 60 * 60
  static let deleteAfter: TimeInterval = 30 * 24 * 60 * 60
  static let clockTolerance: TimeInterval = 60 * 60

  static func of(_ manifest: OfflineManifest, seen: Date?, now: Date) -> OfflineAccess {
    let mark = max(seen ?? manifest.checkedAt, manifest.checkedAt)
    let latest = max(mark, now)
    if latest >= manifest.checkedAt.addingTimeInterval(deleteAfter) { return .overdue }
    if mark.timeIntervalSince(now) > clockTolerance { return .clock }
    if let expires = manifest.facts.expiresAt, expires <= latest { return .expired }
    if latest >= manifest.checkedAt.addingTimeInterval(lockAfter) { return .unchecked }
    return .open
  }
}

enum OfflineStoreError: Error, Equatable {
  case closed
  case changed
  case missingBlob
  case invalid
}

final class OfflineStore: @unchecked Sendable {
  private let root: URL
  private let lock = NSRecursiveLock()
  private let files = FileManager.default
  private var closings: [String: Int] = [:]
  private var scopes: [String: Set<String>] = [:]
  private var pins: [String: [String: Int]] = [:]

  init(root: URL? = nil) {
    self.root =
      root
      ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
      .appendingPathComponent("offline-artifacts", isDirectory: true)
  }

  func scope(for session: AuthSession) -> OfflineScope {
    locked {
      let owner = CommentDraftStore.owner(of: session)
      scopes[session.origin, default: []].insert(owner)
      let path = CommentDraftStore.path(session.origin, owner)
      return OfflineScope(store: self, path: path, closing: closings[path, default: 0])
    }
  }

  func purge(origin: String, keeping session: AuthSession? = nil) {
    locked {
      let kept = session.map(CommentDraftStore.owner)
      for owner in scopes[origin] ?? [] where owner != kept {
        closings[CommentDraftStore.path(origin, owner), default: 0] += 1
      }
      let folder = root.appendingPathComponent(CommentDraftStore.digest(origin), isDirectory: true)
      for entry in listing(folder) where entry.lastPathComponent != kept { discard(entry) }
      if listing(folder).isEmpty { try? files.removeItem(at: folder) }
    }
    emptyTrash()
  }

  func sweep(keeping sessions: [AuthSession]) {
    locked {
      let kept = Set(sessions.map { CommentDraftStore.path($0.origin, CommentDraftStore.owner(of: $0)) })
      for origin in listing(root) where origin.lastPathComponent != Self.trash {
        for owner in listing(origin) {
          let path = "\(origin.lastPathComponent)/\(owner.lastPathComponent)"
          if kept.contains(path) {
            tidy(path)
          } else {
            closings[path, default: 0] += 1
            discard(owner)
          }
        }
        if listing(origin).isEmpty { try? files.removeItem(at: origin) }
      }
    }
    emptyTrash()
  }

  private static let trash = "trash"

  private func tidy(_ path: String) {
    try? files.removeItem(at: folder(path, "tmp"))
    let kept = loadAll(path)
    let newest = Dictionary(grouping: kept, by: \.artifactID).compactMapValues { $0.max { $0.savedAt < $1.savedAt } }
    let current = Set(newest.values.map(\.copyID))
    for copy in listing(folder(path, "copies")) where !current.contains(copy.lastPathComponent) {
      let manifest = copy.appendingPathComponent("manifest.json")
      if files.fileExists(atPath: manifest.path), (try? Data(contentsOf: manifest)) == nil { continue }
      try? files.removeItem(at: copy)
    }
    collect(path)
  }

  private func discard(_ url: URL) {
    let trash = root.appendingPathComponent(Self.trash, isDirectory: true)
    do {
      try makeFolder(trash)
      try files.moveItem(at: url, to: trash.appendingPathComponent(UUID().uuidString))
    } catch {
      try? files.removeItem(at: url)
    }
  }

  func emptyTrash() {
    let trash = root.appendingPathComponent(Self.trash, isDirectory: true)
    guard !listing(trash).isEmpty else { return }
    DispatchQueue.global(qos: .utility).async { [files] in
      for entry in (try? files.contentsOfDirectory(at: trash, includingPropertiesForKeys: nil)) ?? [] {
        try? files.removeItem(at: entry)
      }
    }
  }

  fileprivate func isOpen(_ scope: OfflineScope) -> Bool {
    locked { closings[scope.path, default: 0] == scope.closing }
  }

  fileprivate func write<T>(_ scope: OfflineScope, _ body: () throws -> T) throws -> T {
    try locked {
      guard closings[scope.path, default: 0] == scope.closing else { throw OfflineStoreError.closed }
      return try body()
    }
  }

  fileprivate func stage(_ data: Data, capture: String, _ path: String) throws -> String {
    let sha256 = Self.sha256(data)
    let folder = folder(path, "tmp").appendingPathComponent(capture, isDirectory: true)
    try makeFolder(folder)
    try save(data, to: folder.appendingPathComponent(sha256))
    return sha256
  }

  fileprivate func read(_ sha256: String, capture: String?, _ path: String) -> Data? {
    guard OfflineResource.isSHA256(sha256) else { return nil }
    var places = [folder(path, "blobs").appendingPathComponent(sha256)]
    if let capture { places.insert(folder(path, "tmp").appendingPathComponent(capture).appendingPathComponent(sha256), at: 0) }
    for place in places {
      if let data = try? Data(contentsOf: place), Self.sha256(data) == sha256 { return data }
    }
    return nil
  }

  fileprivate func commit(_ manifest: OfflineManifest, capture: String, replacing base: String?, _ path: String) throws {
    guard Self.isCopyID(manifest.copyID) else { throw OfflineStoreError.invalid }
    let existing = loadAll(path).filter { $0.artifactID == manifest.artifactID }
    if let base, !existing.contains(where: { $0.copyID == base }) { throw OfflineStoreError.changed }
    let staged = folder(path, "tmp").appendingPathComponent(capture, isDirectory: true)
    let blobs = folder(path, "blobs")
    try makeFolder(blobs)
    for sha256 in manifest.blobs {
      guard OfflineResource.isSHA256(sha256) else { throw OfflineStoreError.invalid }
      let blob = blobs.appendingPathComponent(sha256)
      if files.fileExists(atPath: blob.path), read(sha256, capture: nil, path) != nil { continue }
      let source = staged.appendingPathComponent(sha256)
      guard files.fileExists(atPath: source.path) else { throw OfflineStoreError.missingBlob }
      try? files.removeItem(at: blob)
      try files.moveItem(at: source, to: blob)
    }
    try saveManifest(manifest, path)
    for old in existing where old.copyID != manifest.copyID { try? files.removeItem(at: copy(old.copyID, path)) }
    try? files.removeItem(at: staged)
    collect(path)
  }

  fileprivate func saveManifest(_ manifest: OfflineManifest, _ path: String) throws {
    let folder = copy(manifest.copyID, path)
    try makeFolder(folder)
    try save(try JSONEncoder().encode(manifest), to: folder.appendingPathComponent("manifest.json"))
  }

  fileprivate func loadAll(_ path: String) -> [OfflineManifest] {
    listing(folder(path, "copies")).compactMap { copy in
      guard let data = try? Data(contentsOf: copy.appendingPathComponent("manifest.json")),
        let manifest = try? JSONDecoder().decode(OfflineManifest.self, from: data),
        manifest.schema == OfflineManifest.currentSchema, manifest.copyID == copy.lastPathComponent
      else { return nil }
      return manifest
    }
  }

  fileprivate func load(_ path: String) -> [OfflineManifest] {
    Dictionary(grouping: loadAll(path), by: \.artifactID).values.compactMap { $0.max { $0.savedAt < $1.savedAt } }
  }

  fileprivate func remove(artifactID: String, _ path: String) {
    for manifest in loadAll(path) where manifest.artifactID == artifactID {
      try? files.removeItem(at: copy(manifest.copyID, path))
    }
    collect(path)
  }

  fileprivate func dropStage(_ capture: String, _ path: String) {
    try? files.removeItem(at: folder(path, "tmp").appendingPathComponent(capture, isDirectory: true))
  }

  fileprivate func marks(_ path: String) -> [String: Date] {
    (try? Data(contentsOf: folder(path, "clock.json")))
      .flatMap { try? JSONDecoder().decode([String: Date].self, from: $0) } ?? [:]
  }

  fileprivate func saveMarks(_ marks: [String: Date], _ path: String) throws {
    try makeFolder(folder(path, nil))
    try save(try JSONEncoder().encode(marks), to: folder(path, "clock.json"))
  }

  fileprivate func pin(_ blobs: Set<String>, _ path: String) {
    for blob in blobs { pins[path, default: [:]][blob, default: 0] += 1 }
  }

  fileprivate func unpin(_ blobs: Set<String>, _ path: String) {
    locked {
      for blob in blobs {
        let left = (pins[path]?[blob] ?? 0) - 1
        pins[path]?[blob] = left > 0 ? left : nil
      }
      collect(path)
    }
  }

  fileprivate func collect(_ path: String) {
    let copies = listing(folder(path, "copies"))
    let manifests = loadAll(path)
    guard manifests.count == copies.count else { return }
    let used = manifests.reduce(into: Set(pins[path]?.keys.map { $0 } ?? [])) { $0.formUnion($1.blobs) }
    for blob in listing(folder(path, "blobs")) where !used.contains(blob.lastPathComponent) {
      try? files.removeItem(at: blob)
    }
  }

  private func folder(_ path: String, _ name: String?) -> URL {
    let account = root.appendingPathComponent(path, isDirectory: true)
    return name.map { account.appendingPathComponent($0) } ?? account
  }

  private func copy(_ id: String, _ path: String) -> URL {
    folder(path, "copies").appendingPathComponent(id, isDirectory: true)
  }

  private func listing(_ url: URL) -> [URL] {
    (try? files.contentsOfDirectory(at: url, includingPropertiesForKeys: nil)) ?? []
  }

  private func makeFolder(_ url: URL) throws {
    try files.createDirectory(
      at: url, withIntermediateDirectories: true, attributes: [.protectionKey: FileProtectionType.complete])
    var folder = root
    var values = URLResourceValues()
    values.isExcludedFromBackup = true
    try folder.setResourceValues(values)
  }

  private func save(_ data: Data, to url: URL) throws {
    try data.write(to: url, options: [.atomic, .completeFileProtection])
  }

  private func locked<T>(_ body: () throws -> T) rethrows -> T {
    lock.lock()
    defer { lock.unlock() }
    return try body()
  }

  static func sha256(_ data: Data) -> String {
    SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
  }

  static func newCopyID() -> String {
    UUID().uuidString.lowercased().replacingOccurrences(of: "-", with: "")
  }

  static func isCopyID(_ value: String) -> Bool {
    value.utf8.count == 32 && value.utf8.allSatisfy { (48...57).contains($0) || (97...102).contains($0) }
  }
}

struct OfflineScope: Sendable {
  fileprivate let store: OfflineStore
  fileprivate let path: String
  fileprivate let closing: Int

  var isOpen: Bool { store.isOpen(self) }

  func load() -> [OfflineManifest] { (try? store.write(self) { store.load(path) }) ?? [] }

  func stage(_ data: Data, capture: String) throws -> String {
    try store.write(self) { try store.stage(data, capture: capture, path) }
  }

  func read(_ sha256: String, capture: String? = nil) -> Data? {
    guard isOpen else { return nil }
    return store.read(sha256, capture: capture, path)
  }

  func commit(_ manifest: OfflineManifest, capture: String, replacing base: String?) throws {
    try store.write(self) { try store.commit(manifest, capture: capture, replacing: base, path) }
  }

  func update(_ manifest: OfflineManifest) throws {
    try store.write(self) {
      guard store.loadAll(path).contains(where: { $0.copyID == manifest.copyID }) else { throw OfflineStoreError.changed }
      try store.saveManifest(manifest, path)
      store.collect(path)
    }
  }

  func remove(artifactID: String) { try? store.write(self) { store.remove(artifactID: artifactID, path) } }

  func dropStage(_ capture: String) { try? store.write(self) { store.dropStage(capture, path) } }

  func marks() -> [String: Date] { (try? store.write(self) { store.marks(path) }) ?? [:] }

  func saveMarks(_ marks: [String: Date]) { try? store.write(self) { try store.saveMarks(marks, path) } }

  func content(_ manifest: OfflineManifest, pageID: String?, capture: String? = nil) -> OfflineContent? {
    try? store.write(self) {
      guard let document = manifest.document(pageID: pageID) else { throw OfflineStoreError.invalid }
      let blobs = Set(document.entries.map(\.sha256))
      store.pin(blobs, path)
      return OfflineContent(manifest: manifest, document: document, scope: self, capture: capture)
    }
  }

  fileprivate func unpin(_ blobs: Set<String>) { store.unpin(blobs, path) }
}

final class OfflineContent: Sendable {
  let manifest: OfflineManifest
  let document: OfflineDocument
  private let scope: OfflineScope
  private let capture: String?

  fileprivate init(manifest: OfflineManifest, document: OfflineDocument, scope: OfflineScope, capture: String?) {
    self.manifest = manifest
    self.document = document
    self.scope = scope
    self.capture = capture
  }

  deinit { scope.unpin(Set(document.entries.map(\.sha256))) }

  func data(_ entry: OfflineEntry) -> Data? { scope.read(entry.sha256, capture: capture) }
}

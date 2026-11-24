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
  var fetchedAt: Date?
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
  var suspended = false
  var homeID: String?
  var aliases: [String: String] = [:]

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

  static let home = "home"

  func document(ref: String?) -> OfflineDocument? {
    guard let ref, ref != Self.home, ref != homeID else { return document(pageID: nil) }
    if let listed = document(pageID: ref) { return listed }
    guard let target = aliases[ref] else { return nil }
    return document(pageID: target == Self.home ? nil : target)
  }
}

enum OfflineAccess: Equatable, Sendable {
  case open
  case unchecked
  case expired
  case clock
  case signIn
  case suspended
  case overdue

  static let lockAfter: TimeInterval = 7 * 24 * 60 * 60
  static let deleteAfter: TimeInterval = 30 * 24 * 60 * 60
  static let clockTolerance: TimeInterval = 60 * 60

  static func of(_ manifest: OfflineManifest, seen: Date?, now: Date) -> OfflineAccess {
    let mark = max(seen ?? manifest.checkedAt, manifest.checkedAt)
    let latest = max(mark, now)
    if latest >= manifest.checkedAt.addingTimeInterval(deleteAfter) { return .overdue }
    if manifest.suspended { return .suspended }
    if mark.timeIntervalSince(now) > clockTolerance { return .clock }
    if let expires = manifest.facts.expiresAt, expires <= latest { return .expired }
    if latest >= manifest.checkedAt.addingTimeInterval(lockAfter) { return .unchecked }
    return .open
  }

  static func deadline(_ manifest: OfflineManifest) -> Date {
    let lock = manifest.checkedAt.addingTimeInterval(lockAfter)
    return min(manifest.facts.expiresAt ?? lock, lock)
  }
}

enum OfflineStoreError: Error, Equatable {
  case closed
  case changed
  case superseded
  case missingBlob
  case invalid
  case unavailable
}

struct OfflineShelfFiles: Sendable {
  var manifests: [OfflineManifest] = []
  var marks: [String: Date] = [:]
  var complete = true
}

final class OfflineStore: @unchecked Sendable {
  private let root: URL
  private let state = NSLock()
  private let io = DispatchQueue(label: "agnes-offline-store", qos: .userInitiated)
  private let files = FileManager.default
  private let readData: @Sendable (URL) -> Data?
  private var closings: [String: Int] = [:]
  private var scopes: [String: Set<String>] = [:]
  private var pins: [String: [String: Int]] = [:]
  private var policies: [String: Int] = [:]

  init(root: URL? = nil, readData: @escaping @Sendable (URL) -> Data? = { try? Data(contentsOf: $0) }) {
    self.readData = readData
    self.root =
      root
      ?? FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
      .appendingPathComponent("offline-artifacts", isDirectory: true)
  }

  func scope(for session: AuthSession) -> OfflineScope {
    state.withLock {
      let owner = CommentDraftStore.owner(of: session)
      scopes[session.origin, default: []].insert(owner)
      let path = CommentDraftStore.path(session.origin, owner)
      return OfflineScope(store: self, path: path, closing: closings[path, default: 0])
    }
  }

  func purge(origin: String, keeping session: AuthSession? = nil) {
    let kept = session.map(CommentDraftStore.owner)
    state.withLock {
      for owner in scopes[origin] ?? [] where owner != kept {
        closings[CommentDraftStore.path(origin, owner), default: 0] += 1
      }
    }
    io.async { [self] in
      let folder = root.appendingPathComponent(CommentDraftStore.digest(origin), isDirectory: true)
      for entry in listing(folder) where entry.lastPathComponent != kept { discard(entry) }
      if listing(folder).isEmpty { try? files.removeItem(at: folder) }
      emptyTrash()
    }
  }

  func sweep(keeping sessions: [AuthSession]) {
    let kept = Set(sessions.map { CommentDraftStore.path($0.origin, CommentDraftStore.owner(of: $0)) })
    io.async { [self] in
      for origin in listing(root) where origin.lastPathComponent != Self.trash {
        for owner in listing(origin) {
          let path = "\(origin.lastPathComponent)/\(owner.lastPathComponent)"
          if kept.contains(path) {
            tidy(path)
          } else if !isInUse(path) {
            discard(owner)
          }
        }
        if listing(origin).isEmpty { try? files.removeItem(at: origin) }
      }
      emptyTrash()
    }
  }

  func flush() { io.sync {} }

  private static let trash = "trash"

  private func isInUse(_ path: String) -> Bool {
    state.withLock {
      scopes.contains { origin, owners in
        owners.contains { CommentDraftStore.path(origin, $0) == path && closings[path, default: 0] == 0 }
      }
    }
  }

  private func tidy(_ path: String) {
    try? files.removeItem(at: folder(path, "tmp"))
    let shelf = loadAll(path)
    guard shelf.complete else { return }
    let current = Set(newest(shelf.manifests).map(\.copyID))
    for copy in listing(folder(path, "copies")) where !current.contains(copy.lastPathComponent) {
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

  private func emptyTrash() {
    let trash = root.appendingPathComponent(Self.trash, isDirectory: true)
    for entry in listing(trash) { try? files.removeItem(at: entry) }
  }

  fileprivate func isOpen(_ scope: OfflineScope) -> Bool {
    state.withLock { closings[scope.path, default: 0] == scope.closing }
  }

  fileprivate func write<T>(_ scope: OfflineScope, _ body: () throws -> T) throws -> T {
    try io.sync {
      guard isOpen(scope) else { throw OfflineStoreError.closed }
      return try body()
    }
  }

  fileprivate func policy(_ artifactID: String, _ path: String) -> Int {
    state.withLock { policies[path, default: 0] + policies["\(path)/\(artifactID)", default: 0] }
  }

  fileprivate func advancePolicy(_ artifactID: String, _ path: String) {
    state.withLock { policies["\(path)/\(artifactID)", default: 0] += 1 }
  }

  fileprivate func advancePolicies(_ path: String) {
    state.withLock { policies[path, default: 0] += 1 }
  }

  fileprivate func removeAll(_ path: String) {
    for var manifest in loadAll(path).manifests where !manifest.suspended {
      manifest.suspended = true
      try? saveManifest(manifest, path)
    }
    for copy in listing(folder(path, "copies")) { try? files.removeItem(at: copy) }
    try? files.removeItem(at: folder(path, "clock.json"))
    collect(path)
  }

  fileprivate func later(_ scope: OfflineScope, _ body: @escaping @Sendable () -> Void) {
    io.async { [self] in
      if isOpen(scope) { body() }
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
      if let data = readData(place), Self.sha256(data) == sha256 { return data }
    }
    return nil
  }

  fileprivate func commit(_ manifest: OfflineManifest, capture: String, replacing base: String?, _ path: String) throws {
    guard Self.isCopyID(manifest.copyID) else { throw OfflineStoreError.invalid }
    let shelf = loadAll(path)
    guard shelf.complete else { throw OfflineStoreError.unavailable }
    let existing = shelf.manifests.filter { $0.artifactID == manifest.artifactID }
    if let base, !existing.contains(where: { $0.copyID == base }) { throw OfflineStoreError.changed }
    let staged = folder(path, "tmp").appendingPathComponent(capture, isDirectory: true)
    let blobs = folder(path, "blobs")
    try makeFolder(blobs)
    for sha256 in manifest.blobs {
      guard OfflineResource.isSHA256(sha256) else { throw OfflineStoreError.invalid }
      let blob = blobs.appendingPathComponent(sha256)
      let source = staged.appendingPathComponent(sha256)
      if read(sha256, capture: nil, path) != nil { continue }
      guard files.fileExists(atPath: source.path) else { throw OfflineStoreError.missingBlob }
      guard rename(source.path, blob.path) == 0 else { throw OfflineStoreError.unavailable }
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

  fileprivate func loadAll(_ path: String) -> OfflineShelfFiles {
    var shelf = OfflineShelfFiles()
    for copy in listing(folder(path, "copies")) {
      let file = copy.appendingPathComponent("manifest.json")
      guard let data = readData(file) else {
        if files.fileExists(atPath: file.path) { shelf.complete = false }
        continue
      }
      guard let manifest = try? JSONDecoder().decode(OfflineManifest.self, from: data),
        manifest.schema == OfflineManifest.currentSchema, manifest.copyID == copy.lastPathComponent
      else { continue }
      shelf.manifests.append(manifest)
    }
    return shelf
  }

  fileprivate func load(_ path: String) -> OfflineShelfFiles {
    var shelf = loadAll(path)
    shelf.manifests = newest(shelf.manifests)
    let clock = folder(path, "clock.json")
    if let data = readData(clock) {
      shelf.marks = (try? JSONDecoder().decode([String: Date].self, from: data)) ?? [:]
    } else if files.fileExists(atPath: clock.path) {
      shelf.complete = false
    }
    return shelf
  }

  private func newest(_ manifests: [OfflineManifest]) -> [OfflineManifest] {
    Dictionary(grouping: manifests, by: \.artifactID).values.compactMap { $0.max { $0.savedAt < $1.savedAt } }
  }

  fileprivate func remove(artifactID: String, _ path: String) {
    for manifest in loadAll(path).manifests where manifest.artifactID == artifactID {
      try? files.removeItem(at: copy(manifest.copyID, path))
    }
    collect(path)
  }

  fileprivate func dropStage(_ capture: String, _ path: String) {
    try? files.removeItem(at: folder(path, "tmp").appendingPathComponent(capture, isDirectory: true))
  }

  fileprivate func saveMarks(_ marks: [String: Date], _ path: String) {
    let clock = folder(path, "clock.json")
    if files.fileExists(atPath: clock.path), readData(clock) == nil { return }
    guard let data = try? JSONEncoder().encode(marks), (try? makeFolder(folder(path, nil))) != nil else { return }
    try? save(data, to: clock)
  }

  fileprivate func pin(_ blobs: Set<String>, _ path: String) {
    state.withLock { for blob in blobs { pins[path, default: [:]][blob, default: 0] += 1 } }
  }

  fileprivate func unpin(_ blobs: Set<String>, _ path: String) {
    state.withLock {
      for blob in blobs {
        let left = (pins[path]?[blob] ?? 0) - 1
        pins[path]?[blob] = left > 0 ? left : nil
      }
    }
    io.async { [self] in collect(path) }
  }

  fileprivate func collect(_ path: String) {
    let copies = listing(folder(path, "copies"))
    let manifests = loadAll(path).manifests
    guard manifests.count == copies.count else { return }
    let pinned = state.withLock { Set(pins[path]?.keys.map { $0 } ?? []) }
    let used = manifests.reduce(into: pinned) { $0.formUnion($1.blobs) }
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

  func load() throws -> OfflineShelfFiles { try store.write(self) { store.load(path) } }

  func library(_ readerOrigin: String) -> [String: OfflineEntry] {
    var entries: [String: OfflineEntry] = [:]
    for manifest in (try? load())?.manifests ?? [] where manifest.readerOrigin == readerOrigin {
      for entry in manifest.documents.flatMap(\.resources) where entry.fetchedAt != nil {
        if let known = entries[entry.path]?.fetchedAt, known >= entry.fetchedAt ?? known { continue }
        entries[entry.path] = entry
      }
    }
    return entries
  }

  func stage(_ data: Data, capture: String) throws -> String {
    try store.write(self) { try store.stage(data, capture: capture, path) }
  }

  func read(_ sha256: String, capture: String? = nil) -> Data? {
    guard isOpen, let data = store.read(sha256, capture: capture, path), isOpen else { return nil }
    return data
  }

  func policy(_ artifactID: String) -> Int { store.policy(artifactID, path) }

  func advancePolicy(_ artifactID: String) { store.advancePolicy(artifactID, path) }

  func commit(_ manifest: OfflineManifest, capture: String, replacing base: String?, policy: Int) throws {
    try store.write(self) {
      guard store.policy(manifest.artifactID, path) == policy else { throw OfflineStoreError.superseded }
      try store.commit(manifest, capture: capture, replacing: base, path)
    }
  }

  func update(_ manifest: OfflineManifest, policy: Int) throws {
    try store.write(self) {
      guard store.policy(manifest.artifactID, path) == policy else { throw OfflineStoreError.superseded }
      let shelf = store.loadAll(path)
      guard shelf.manifests.contains(where: { $0.copyID == manifest.copyID }) else {
        throw shelf.complete ? OfflineStoreError.changed : OfflineStoreError.unavailable
      }
      try store.saveManifest(manifest, path)
      store.collect(path)
    }
  }

  func remove(artifactID: String) { store.later(self) { store.remove(artifactID: artifactID, path) } }

  func advancePolicies() { store.advancePolicies(path) }

  func removeAll() { try? store.write(self) { store.removeAll(path) } }

  func dropStage(_ capture: String) { store.later(self) { store.dropStage(capture, path) } }

  func saveMarks(_ marks: [String: Date]) { store.later(self) { store.saveMarks(marks, path) } }

  func content(_ manifest: OfflineManifest, pageID: String?, capture: String? = nil) -> OfflineContent? {
    guard isOpen, let document = manifest.document(pageID: pageID) else { return nil }
    store.pin(Set(document.entries.map(\.sha256)), path)
    return OfflineContent(manifest: manifest, document: document, scope: self, capture: capture)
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

  var isOpen: Bool { scope.isOpen }

  func data(_ entry: OfflineEntry) -> Data? { scope.read(entry.sha256, capture: capture) }
}

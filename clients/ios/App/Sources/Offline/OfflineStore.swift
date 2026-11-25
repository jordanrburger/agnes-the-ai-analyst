import CryptoKit
import Foundation

enum OfflineKind: String, Codable, Sendable {
  case manual
  case automatic
}

enum OfflineReach: Equatable, Sendable {
  case whole
  case readPage
}

enum OfflineArrival: Equatable, Sendable {
  case read(Date)
  case listed(Date, phone: Date)

  var phone: Date {
    switch self {
    case .read(let date): date
    case .listed(_, let date): date
    }
  }
}

struct OfflineEntryTerms: Sendable {
  var arrival: OfflineArrival?
  var limits: OfflineShelfLimits
  var now: Date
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
  var index: OfflineSpaceIndex?
  var hasEveryPage: Bool?
  var settledMembers: [String: OfflineRefusal]?

  var isWhole: Bool { kind == .manual || hasEveryPage == true }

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

  var landing: String? { !shows(pageID: nil) ? documents.first?.pageID : nil }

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

  static let lockAfter: TimeInterval = 14 * 24 * 60 * 60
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
  case overBudget
  case removed
  case missingBlob
  case invalid
  case unavailable
}

struct OfflineUsage: Equatable, Sendable {
  var manual = 0
  var automatic = 0

  init(_ manifests: some Sequence<OfflineManifest>, comments: [String: Int] = [:]) {
    var sizes: [String: Int] = [:]
    var kept: Set<String> = []
    for manifest in manifests {
      let bytes = comments[manifest.copyID] ?? 0
      if manifest.kind == .manual { manual += bytes } else { automatic += bytes }
      for entry in manifest.documents.flatMap(\.entries) {
        sizes[entry.sha256] = entry.size
        if manifest.kind == .manual { kept.insert(entry.sha256) }
      }
    }
    for (sha256, size) in sizes {
      if kept.contains(sha256) { manual += size } else { automatic += size }
    }
  }
}

struct OfflineShelfLimits: Sendable {
  var bytes = 1024 * 1024 * 1024
  var keep: TimeInterval = 14 * 24 * 60 * 60
}

struct OfflineDates: Codable, Equatable, Sendable {
  var opened: [String: Date] = [:]
  var since: [String: Date] = [:]
  var tried: [String: Date] = [:]

  var isAnchored: Bool { opened.keys.allSatisfy { since[$0] != nil } }

  mutating func open(_ artifactID: String, at date: Date) {
    opened[artifactID] = date
    since[artifactID] = nil
  }

  mutating func open(_ artifactID: String, listedAt server: Date, phone: Date) {
    guard let known = opened[artifactID] else {
      opened[artifactID] = phone
      since[artifactID] = server
      return
    }
    guard let counted = since[artifactID], server > counted else { return }
    since[artifactID] = server
    opened[artifactID] = max(known, phone)
  }

  mutating func anchor(to serverTime: Date) {
    for id in opened.keys where since[id] == nil { since[id] = serverTime }
  }

  func isExpired(_ artifactID: String, serverTime: Date?, keep: TimeInterval) -> Bool {
    guard let serverTime, let date = since[artifactID] else { return false }
    return serverTime.timeIntervalSince(date) >= keep
  }
}

struct OfflineRemovals: Codable, Equatable, Sendable {
  static let unknown = Date.distantFuture
  static let keep: TimeInterval = 30 * 24 * 60 * 60

  var floor: Date?
  var items: [String: Date] = [:]

  var isEmpty: Bool { floor == nil && items.isEmpty }

  var isAnchored: Bool { floor != Self.unknown && !items.values.contains(Self.unknown) }

  func blocks(_ artifactID: String, openedAt: Date) -> Bool {
    [floor, items[artifactID]].contains { $0.map { openedAt <= $0 } ?? false }
  }

  mutating func merge(_ other: OfflineRemovals) {
    if let date = other.floor { floor = floor.map { max($0, date) } ?? date }
    items.merge(other.items) { max($0, $1) }
  }

  mutating func anchor(to serverTime: Date, except settling: Set<String> = []) {
    if floor == Self.unknown { floor = serverTime }
    for (id, date) in items where !settling.contains(id) {
      if date == Self.unknown { items[id] = serverTime }
      if serverTime.timeIntervalSince(date) >= Self.keep { items[id] = nil }
    }
  }
}

struct OfflineShelfFiles: Sendable {
  var manifests: [OfflineManifest] = []
  var marks: [String: Date] = [:]
  var comments: [String: Int] = [:]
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
  private var holds: [String: [String: Int]] = [:]
  private var evicted: Set<String> = []
  private var dates: [String: OfflineDates] = [:]
  private var damaged: Set<String> = []
  private var removals: [String: OfflineRemovals] = [:]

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
        dates[CommentDraftStore.path(origin, owner)] = nil
        removals[CommentDraftStore.path(origin, owner)] = nil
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
  private static let cleared = "cleared"

  fileprivate func markCleared(_ path: String, floor: Date?) {
    let data = floor.flatMap { try? JSONEncoder().encode(OfflineRemovals(floor: $0)) } ?? Data()
    try? data.write(to: folder(path, Self.cleared), options: [.atomic, .completeFileProtection])
  }

  private func finishClearing(_ path: String) {
    let marker = folder(path, Self.cleared)
    guard files.fileExists(atPath: marker.path) else { return }
    if let data = readData(marker), let floor = try? JSONDecoder().decode(OfflineRemovals.self, from: data) {
      noteRemoved(floor, path)
    }
    removeAll(path)
  }

  private func isInUse(_ path: String) -> Bool {
    state.withLock {
      scopes.contains { origin, owners in
        owners.contains { CommentDraftStore.path(origin, $0) == path && closings[path, default: 0] == 0 }
      }
    }
  }

  private func tidy(_ path: String) {
    try? files.removeItem(at: folder(path, "tmp"))
    finishClearing(path)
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
    for name in ["clock.json", "dates.json", Self.cleared] {
      try? files.removeItem(at: folder(path, name))
    }
    state.withLock {
      dates[path]?.opened = [:]
      dates[path]?.since = [:]
      dates[path]?.tried = [:]
    }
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

  fileprivate func commit(
    _ manifest: OfflineManifest, capture: String, replacing base: String?, keepsComments: Bool, fence: OfflineFence,
    terms: OfflineEntryTerms?, _ path: String
  ) throws {
    guard Self.isCopyID(manifest.copyID) else { throw OfflineStoreError.invalid }
    let shelf = loadAll(path)
    guard shelf.complete else { throw OfflineStoreError.unavailable }
    let existing = shelf.manifests.filter { $0.artifactID == manifest.artifactID }
    try fence.check()
    if let base, !existing.contains(where: { $0.copyID == base }) { throw OfflineStoreError.changed }
    if manifest.kind == .automatic, existing.contains(where: { $0.kind == .manual }) { throw OfflineStoreError.changed }
    guard readRemovals(path), readDates(path) else { throw OfflineStoreError.unavailable }
    if case .listed(let server, _) = terms?.arrival,
      removals(path)?.blocks(manifest.artifactID, openedAt: server) != false
    { throw OfflineStoreError.removed }
    let victims = try manifest.kind == .automatic ? terms.map { try claim(manifest, shelf.manifests, $0, path) } ?? [] : []
    do {
      try place(manifest, capture: capture, replacing: base, keepsComments: keepsComments, path)
    } catch {
      state.withLock { evicted.subtract(victims.map(\.copyID)) }
      throw error
    }
    for old in existing where old.copyID != manifest.copyID { try? files.removeItem(at: copy(old.copyID, path)) }
    try? files.removeItem(at: folder(path, "tmp").appendingPathComponent(capture, isDirectory: true))
    if !victims.isEmpty { remove(Set(victims.map(\.artifactID)), kind: .automatic, path) }
    settle(manifest, terms, path)
    collect(path)
  }

  private func settle(_ manifest: OfflineManifest, _ terms: OfflineEntryTerms?, _ path: String) {
    let id = manifest.artifactID
    if let arrival = terms?.arrival, manifest.kind == .automatic {
      change(path) { dates in
        switch arrival {
        case .read(let date): if date > dates.opened[id] ?? .distantPast { dates.open(id, at: date) }
        case .listed(let server, let phone): dates.open(id, listedAt: server, phone: phone)
        }
      }
      saveDates(path)
    }
    guard terms?.arrival != nil || manifest.kind == .manual, removals(path)?.items[id] != nil else { return }
    state.withLock { removals[path]?.items[id] = nil }
    saveRemovals(path)
  }

  private func claim(
    _ manifest: OfflineManifest, _ shelf: [OfflineManifest], _ terms: OfflineEntryTerms, _ path: String
  ) throws -> [OfflineManifest] {
    let replaced = newest(shelf).first { $0.artifactID == manifest.artifactID }
    let bytes = replaced.flatMap { commentBytes([$0], path)[$0.copyID] }
    return try claim(manifest, comments: bytes, shelf, terms, path)
  }

  private func claim(
    _ manifest: OfflineManifest, comments own: Int?, _ shelf: [OfflineManifest], _ terms: OfflineEntryTerms,
    _ path: String
  ) throws -> [OfflineManifest] {
    let others = newest(shelf).filter { $0.artifactID != manifest.artifactID }
    var comments = commentBytes(others, path)
    comments[manifest.copyID] = own
    return try state.withLock {
      let dates = self.dates[path] ?? OfflineDates()
      let date = [dates.opened[manifest.artifactID], terms.arrival?.phone].compactMap { $0 }.max() ?? terms.now
      func opened(_ manifest: OfflineManifest) -> Date { dates.opened[manifest.artifactID] ?? terms.now }
      var kept = others + [manifest]
      var victims: [OfflineManifest] = []
      let older = others.filter { $0.kind == .automatic && opened($0) < date }.sorted { opened($0) < opened($1) }
      for candidate in older where OfflineUsage(kept, comments: comments).automatic > terms.limits.bytes {
        guard holds[path]?[candidate.artifactID] == nil else { continue }
        kept.removeAll { $0.copyID == candidate.copyID }
        victims.append(candidate)
      }
      guard OfflineUsage(kept, comments: comments).automatic <= terms.limits.bytes else {
        throw OfflineStoreError.overBudget
      }
      for victim in victims {
        evicted.insert(victim.copyID)
        policies["\(path)/\(victim.artifactID)", default: 0] += 1
      }
      return victims
    }
  }

  private func place(
    _ manifest: OfflineManifest, capture: String, replacing base: String?, keepsComments: Bool, _ path: String
  ) throws {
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
    if keepsComments, let base, let kept = comments(base, path)?.keeping(manifest) {
      try makeFolder(copy(manifest.copyID, path))
      try save(try JSONEncoder().encode(kept), to: commentsFile(manifest.copyID, path))
    }
    try saveManifest(manifest, path)
  }

  fileprivate func saveManifest(_ manifest: OfflineManifest, _ path: String) throws {
    let folder = copy(manifest.copyID, path)
    try makeFolder(folder)
    try save(try JSONEncoder().encode(manifest), to: folder.appendingPathComponent("manifest.json"))
  }

  private func commentsFile(_ copyID: String, _ path: String) -> URL {
    copy(copyID, path).appendingPathComponent("comments.json")
  }

  private func commentBytes(_ manifests: [OfflineManifest], _ path: String) -> [String: Int] {
    manifests.reduce(into: [:]) { found, manifest in
      let attributes = try? files.attributesOfItem(atPath: commentsFile(manifest.copyID, path).path)
      guard let size = attributes?[.size] as? Int, size > 0 else { return }
      if size <= OfflineCommentLimits.notice, comments(manifest.copyID, path)?.isEmpty != false { return }
      found[manifest.copyID] = size
    }
  }

  fileprivate func comments(_ copyID: String, _ path: String) -> OfflineComments? {
    guard let data = readData(commentsFile(copyID, path)),
      let found = try? JSONDecoder().decode(OfflineComments.self, from: data),
      found.schema == OfflineComments.currentSchema
    else { return nil }
    return found
  }

  fileprivate func saveComments(
    _ data: Data, counted: Int, of manifest: OfflineManifest, _ shelf: [OfflineManifest], terms: OfflineEntryTerms?,
    _ path: String
  ) throws {
    var victims: [OfflineManifest] = []
    if manifest.kind == .automatic, let terms {
      guard readDates(path) else { throw OfflineStoreError.unavailable }
      victims = try claim(manifest, comments: counted, shelf, terms, path)
    }
    do {
      try save(data, to: commentsFile(manifest.copyID, path))
    } catch {
      state.withLock { evicted.subtract(victims.map(\.copyID)) }
      throw error
    }
    if !victims.isEmpty { remove(Set(victims.map(\.artifactID)), kind: .automatic, path) }
  }

  fileprivate func pruneComments(_ manifest: OfflineManifest, _ path: String) {
    guard let found = comments(manifest.copyID, path) else { return }
    let kept = found.keeping(manifest)
    guard kept != found else { return }
    let file = commentsFile(manifest.copyID, path)
    guard let data = try? JSONEncoder().encode(kept), (try? save(data, to: file)) != nil else {
      try? files.removeItem(at: file)
      return
    }
  }

  fileprivate func removeWiderComments(_ artifactID: String, _ path: String) -> Bool {
    let wider = loadAll(path).manifests.contains {
      $0.artifactID == artifactID && comments($0.copyID, path)?.seesEveryone == true
    }
    if wider { removeComments(artifactID, path) }
    return wider
  }

  fileprivate func removeComments(_ artifactID: String, _ path: String) {
    for manifest in loadAll(path).manifests where manifest.artifactID == artifactID {
      try? files.removeItem(at: commentsFile(manifest.copyID, path))
    }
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
    finishClearing(path)
    var shelf = loadAll(path)
    shelf.manifests = newest(shelf.manifests)
    shelf.comments = commentBytes(shelf.manifests, path)
    let clock = folder(path, "clock.json")
    if let data = readData(clock) {
      shelf.marks = (try? JSONDecoder().decode([String: Date].self, from: data)) ?? [:]
    } else if files.fileExists(atPath: clock.path) {
      shelf.complete = false
    }
    if !readDates(path) || !readRemovals(path) { shelf.complete = false }
    return shelf
  }

  private func newest(_ manifests: [OfflineManifest]) -> [OfflineManifest] {
    Dictionary(grouping: manifests, by: \.artifactID).values.compactMap { $0.max { $0.savedAt < $1.savedAt } }
  }

  fileprivate func remove(_ artifacts: Set<String>, kind: OfflineKind?, _ path: String) {
    for manifest in loadAll(path).manifests where artifacts.contains(manifest.artifactID) {
      if kind == nil || manifest.kind == kind { try? files.removeItem(at: copy(manifest.copyID, path)) }
    }
    state.withLock {
      for id in artifacts {
        dates[path]?.opened[id] = nil
        dates[path]?.since[id] = nil
        dates[path]?.tried[id] = nil
      }
    }
    saveDates(path)
    collect(path)
  }

  fileprivate func evict(
    _ limits: OfflineShelfLimits, now: Date, serverTime: Date?, _ path: String
  ) -> [OfflineManifest] {
    let shelf = loadAll(path)
    guard shelf.complete, readDates(path) else { return [] }
    let restarts = state.withLock { damaged.remove(path) != nil }
    var kept = newest(shelf.manifests)
    var automatic = kept.filter { $0.kind == .automatic }
    let dates = state.withLock { () -> OfflineDates in
      var current = dates[path] ?? OfflineDates()
      for manifest in automatic where current.opened[manifest.artifactID] == nil {
        current.open(manifest.artifactID, at: now)
      }
      dates[path] = current
      return current
    }
    if restarts {
      saveDates(path)
      return []
    }
    let comments = commentBytes(kept, path)
    func opened(_ manifest: OfflineManifest) -> Date { dates.opened[manifest.artifactID] ?? now }
    automatic.sort { opened($0) < opened($1) }
    var victims: [OfflineManifest] = []
    var keepsNewer = false
    for manifest in automatic {
      let expired = dates.isExpired(manifest.artifactID, serverTime: serverTime, keep: limits.keep)
      guard expired || !keepsNewer && OfflineUsage(kept, comments: comments).automatic > limits.bytes else { continue }
      let free = state.withLock { () -> Bool in
        guard holds[path]?[manifest.artifactID] == nil else { return false }
        evicted.insert(manifest.copyID)
        policies["\(path)/\(manifest.artifactID)", default: 0] += 1
        return true
      }
      guard free else {
        keepsNewer = true
        continue
      }
      kept.removeAll { $0.copyID == manifest.copyID }
      victims.append(manifest)
    }
    if !victims.isEmpty { remove(Set(victims.map(\.artifactID)), kind: .automatic, path) }
    return victims
  }

  fileprivate func dates(_ path: String) -> OfflineDates? { state.withLock { dates[path] } }

  fileprivate func change(_ path: String, _ body: (inout OfflineDates) -> Void) {
    state.withLock {
      guard var current = dates[path] else { return }
      body(&current)
      dates[path] = current
    }
  }

  fileprivate func saveDates(_ path: String) {
    guard readDates(path), var current = dates(path) else { return }
    let shelf = loadAll(path)
    if shelf.complete {
      let known = Set(shelf.manifests.map(\.artifactID))
      current.opened = current.opened.filter { known.contains($0.key) }
      current.since = current.since.filter { known.contains($0.key) }
      current.tried = current.tried.filter { known.contains($0.key) }
    }
    let file = folder(path, "dates.json")
    if current.opened.isEmpty, current.tried.isEmpty {
      try? files.removeItem(at: file)
      return
    }
    guard let data = try? JSONEncoder().encode(current), (try? makeFolder(folder(path, nil))) != nil else { return }
    try? save(data, to: file)
  }

  private func readDates(_ path: String) -> Bool {
    if dates(path) != nil { return true }
    let file = folder(path, "dates.json")
    let data = readData(file)
    guard data != nil || !files.fileExists(atPath: file.path) else { return false }
    let read = data.flatMap { try? JSONDecoder().decode(OfflineDates.self, from: $0) }
    state.withLock {
      guard dates[path] == nil else { return }
      dates[path] = read ?? OfflineDates()
      if data != nil, read == nil { damaged.insert(path) }
    }
    return true
  }

  fileprivate func removals(_ path: String) -> OfflineRemovals? { state.withLock { removals[path] } }

  fileprivate func noteRemovedNow(_ removed: OfflineRemovals, _ path: String) {
    state.withLock { removals[path]?.merge(removed) }
  }

  fileprivate func noteRemoved(_ removed: OfflineRemovals, _ path: String) {
    guard readRemovals(path) else { return }
    noteRemovedNow(removed, path)
    saveRemovals(path)
  }

  fileprivate func anchorRemovals(to serverTime: Date, except settling: Set<String>, _ path: String) {
    state.withLock { removals[path]?.anchor(to: serverTime, except: settling) }
  }

  fileprivate func settleRemoval(_ artifactID: String, at date: Date, _ path: String) {
    state.withLock {
      if removals[path]?.items[artifactID] != nil { removals[path]?.items[artifactID] = date }
    }
  }

  fileprivate func saveRemovals(_ path: String) {
    guard readRemovals(path), let current = removals(path) else { return }
    let file = folder(path, "removed.json")
    if current.isEmpty {
      try? files.removeItem(at: file)
      return
    }
    guard let data = try? JSONEncoder().encode(current), (try? makeFolder(folder(path, nil))) != nil else { return }
    try? save(data, to: file)
  }

  private func readRemovals(_ path: String) -> Bool {
    if removals(path) != nil { return true }
    let file = folder(path, "removed.json")
    let data = readData(file)
    guard data != nil || !files.fileExists(atPath: file.path) else { return false }
    let read = data.map {
      (try? JSONDecoder().decode(OfflineRemovals.self, from: $0)) ?? OfflineRemovals(floor: OfflineRemovals.unknown)
    }
    state.withLock { if removals[path] == nil { removals[path] = read ?? OfflineRemovals() } }
    return true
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

  fileprivate func isEvicted(_ copyID: String) -> Bool { state.withLock { evicted.contains(copyID) } }

  fileprivate func hold(_ artifactID: String, _ path: String) {
    state.withLock { holds[path, default: [:]][artifactID, default: 0] += 1 }
  }

  fileprivate func release(_ artifactID: String, _ path: String) { state.withLock { drop(artifactID, path) } }

  private func drop(_ artifactID: String, _ path: String) {
    let left = (holds[path]?[artifactID] ?? 0) - 1
    holds[path]?[artifactID] = left > 0 ? left : nil
  }

  fileprivate func pin(_ manifest: OfflineManifest, _ blobs: Set<String>, _ path: String) -> Bool {
    state.withLock {
      guard !evicted.contains(manifest.copyID) else { return false }
      for blob in blobs { pins[path, default: [:]][blob, default: 0] += 1 }
      holds[path, default: [:]][manifest.artifactID, default: 0] += 1
      return true
    }
  }

  fileprivate func unpin(_ manifest: OfflineManifest, _ blobs: Set<String>, _ path: String) {
    state.withLock {
      drop(manifest.artifactID, path)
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

  func commit(
    _ manifest: OfflineManifest, capture: String, replacing base: String?, policy: Int, keepsComments: Bool = false,
    fence: OfflineFence, terms: OfflineEntryTerms? = nil
  ) throws {
    try store.write(self) {
      guard store.policy(manifest.artifactID, path) == policy else { throw OfflineStoreError.superseded }
      try store.commit(
        manifest, capture: capture, replacing: base, keepsComments: keepsComments, fence: fence, terms: terms, path)
    }
  }

  func update(_ manifest: OfflineManifest, policy: Int) throws {
    try store.write(self) {
      guard store.policy(manifest.artifactID, path) == policy else { throw OfflineStoreError.superseded }
      let shelf = store.loadAll(path)
      guard let stored = shelf.manifests.first(where: { $0.copyID == manifest.copyID }) else {
        throw shelf.complete ? OfflineStoreError.changed : OfflineStoreError.unavailable
      }
      var manifest = manifest
      manifest.settledMembers = manifest.index.flatMap { stored.settledMembers(in: $0) }
      try store.saveManifest(manifest, path)
      store.pruneComments(manifest, path)
      store.collect(path)
    }
  }

  func settle(_ states: [String: OfflineMember], asked: OfflineSpaceIndex, copyID: String) throws -> OfflineManifest? {
    try store.write(self) {
      guard var stored = store.loadAll(path).manifests.first(where: { $0.copyID == copyID }) else { return nil }
      guard stored.settle(states, asked: asked) else { return stored }
      try store.saveManifest(stored, path)
      return stored
    }
  }

  func saveComments(
    _ comments: OfflineComments, of manifest: OfflineManifest, policy: Int, fence: OfflineFence,
    terms: OfflineEntryTerms? = nil
  ) throws -> Int {
    let data = try JSONEncoder().encode(comments)
    return try store.write(self) {
      guard store.policy(manifest.artifactID, path) == policy else { throw OfflineStoreError.superseded }
      try fence.check()
      let shelf = store.loadAll(path)
      guard let current = shelf.manifests.first(where: { $0.copyID == manifest.copyID }) else {
        throw shelf.complete ? OfflineStoreError.changed : OfflineStoreError.unavailable
      }
      try store.saveComments(
        data, counted: comments.isEmpty ? 0 : data.count, of: current, shelf.manifests, terms: terms, path)
      store.pruneComments(current, path)
      return comments.isEmpty ? 0 : data.count
    }
  }

  func comments(_ copyID: String) -> OfflineComments? {
    guard isOpen, let found = store.comments(copyID, path), isOpen else { return nil }
    return found
  }

  func removeWiderComments(_ artifactID: String) throws -> Bool {
    try store.write(self) { store.removeWiderComments(artifactID, path) }
  }

  func removeComments(_ artifactID: String) throws {
    try store.write(self) { store.removeComments(artifactID, path) }
  }

  var removals: OfflineRemovals? { store.removals(path) }

  func noteRemoved(_ removed: OfflineRemovals) {
    guard isOpen else { return }
    store.noteRemovedNow(removed, path)
    store.later(self) { store.noteRemoved(removed, path) }
  }

  func settleRemoval(_ artifactID: String, at date: Date) {
    guard isOpen else { return }
    store.settleRemoval(artifactID, at: date, path)
    store.later(self) { store.saveRemovals(path) }
  }

  func anchorRemovals(to serverTime: Date, except settling: Set<String> = []) {
    guard isOpen, removals?.isAnchored == false else { return }
    store.anchorRemovals(to: serverTime, except: settling, path)
    store.later(self) { store.saveRemovals(path) }
  }

  func remove(artifactID: String) { store.later(self) { store.remove([artifactID], kind: nil, path) } }

  func removeAutomatic(_ artifacts: Set<String>) {
    store.later(self) { store.remove(artifacts, kind: .automatic, path) }
  }

  func evict(_ limits: OfflineShelfLimits, now: Date, serverTime: Date?) -> [OfflineManifest] {
    (try? store.write(self) { store.evict(limits, now: now, serverTime: serverTime, path) }) ?? []
  }

  func isEvicted(_ copyID: String) -> Bool { store.isEvicted(copyID) }

  func hold(_ artifactID: String) { store.hold(artifactID, path) }

  func release(_ artifactID: String) { store.release(artifactID, path) }

  var dates: OfflineDates? { store.dates(path) }

  func change(saving: Bool, _ body: (inout OfflineDates) -> Void) {
    guard isOpen else { return }
    store.change(path, body)
    if saving { store.later(self) { store.saveDates(path) } }
  }

  func advancePolicies() { store.advancePolicies(path) }

  func removeAll() { try? store.write(self) { store.removeAll(path) } }

  func markCleared(floor: Date? = nil) { if isOpen { store.markCleared(path, floor: floor) } }

  func removeAllLater() { store.later(self) { store.removeAll(path) } }

  func dropStage(_ capture: String) { store.later(self) { store.dropStage(capture, path) } }

  func saveMarks(_ marks: [String: Date]) { store.later(self) { store.saveMarks(marks, path) } }

  func content(_ manifest: OfflineManifest, pageID: String?, capture: String? = nil) -> OfflineContent? {
    guard isOpen, let document = manifest.document(pageID: pageID) else { return nil }
    guard store.pin(manifest, Set(document.entries.map(\.sha256)), path) else { return nil }
    return OfflineContent(manifest: manifest, document: document, scope: self, capture: capture)
  }

  fileprivate func unpin(_ manifest: OfflineManifest, _ blobs: Set<String>) { store.unpin(manifest, blobs, path) }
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

  deinit { scope.unpin(manifest, Set(document.entries.map(\.sha256))) }

  var isOpen: Bool { scope.isOpen }

  func data(_ entry: OfflineEntry) -> Data? { scope.read(entry.sha256, capture: capture) }
}

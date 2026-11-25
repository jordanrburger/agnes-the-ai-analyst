import Foundation

enum OfflineLimits {
  static let document = 16 * 1024 * 1024
  static let resource = 25 * 1024 * 1024
  static let images = 50 * 1024 * 1024
  static let pages = 200
  static let resources = 500
  static let aliases = 50
  static let total = 200 * 1024 * 1024
  static let libraryAge: TimeInterval = 24 * 60 * 60
  static let metered = 5 * 1024 * 1024
  static let freeSpace: Int64 = 500 * 1024 * 1024
}

struct OfflineDevice: Sendable {
  var now: @Sendable () -> Date
  var hasPasscode: @Sendable () -> Bool
  var freeBytes: @Sendable () -> Int64?
  var uptime: @Sendable () -> TimeInterval = OfflineDevice.uptime

  private static let started = ContinuousClock.now

  static let uptime: @Sendable () -> TimeInterval = {
    let passed = started.duration(to: .now).components
    return TimeInterval(passed.seconds) + TimeInterval(passed.attoseconds) / 1e18
  }
}

typealias OfflineReplay = @MainActor (OfflineContent) async -> OfflineReplayOutcome

enum OfflineReplayOutcome: Equatable, Sendable {
  case complete
  case missing(Int)
  case unfinished
  case unsafe
}

struct OfflineServerMoment: Equatable, Sendable {
  let time: Date
  let uptime: TimeInterval
}

final class OfflineServerClock: @unchecked Sendable {
  private let lock = NSLock()
  private let uptime: @Sendable () -> TimeInterval
  private var latest: OfflineServerMoment?

  init(uptime: @escaping @Sendable () -> TimeInterval = OfflineDevice.uptime) { self.uptime = uptime }

  var moment: OfflineServerMoment? { lock.withLock { latest } }

  var time: Date? { moment?.time }

  var estimate: Date? { moment.map { $0.time.addingTimeInterval(max(0, uptime() - $0.uptime)) } }

  func note(_ time: Date?) { note(time.map { OfflineServerMoment(time: $0, uptime: uptime()) }) }

  func note(_ moment: OfflineServerMoment?) {
    guard let moment else { return }
    lock.withLock { if moment.uptime >= latest?.uptime ?? moment.uptime { latest = moment } }
  }
}

final class OfflineFence: @unchecked Sendable {
  private let lock = NSLock()
  private var closed = false

  func close() { lock.withLock { closed = true } }

  func check() throws {
    if lock.withLock({ closed }) { throw CancellationError() }
  }
}

struct OfflineRead: Hashable, Sendable {
  let artifactID: String
  let pageID: String?
  let version: Int
}

struct OfflineCapture {
  let artifactID: String
  let origin: String
  let kind: OfflineKind
  var reach = OfflineReach.whole
  let base: OfflineManifest?
  let reuse: Bool
  let scope: OfflineScope
  let backend: any OfflineBackend
  let fetcher: any OfflineFetching
  let device: OfflineDevice
  let replay: OfflineReplay
  var total = OfflineLimits.total
  var budget: Int?
  var read: OfflineRead?
  var nested = false
  var asksForSpaces = false
  var fence = OfflineFence()
  var clock = OfflineServerClock()
  var terms: OfflineEntryTerms?
  let policy: Int
  let id = UUID().uuidString

  struct Policy: Equatable {
    let facts: OfflineFacts
    let offered: Bool
    var homeID: String?
    let pages: [OfflinePageRef]
  }

  func run() async throws -> OfflineManifest {
    defer { scope.dropStage(id) }
    guard device.hasPasscode() else { throw OfflineRefusal.noPasscode }
    guard let free = device.freeBytes(), free >= OfflineLimits.freeSpace else { throw OfflineRefusal.noSpace }
    do {
      for _ in 0..<2 {
        if let manifest = try await attempt() { return manifest }
      }
    } catch OfflineStoreError.closed {
      throw OfflineFailure.closed
    } catch OfflineStoreError.changed {
      throw OfflineFailure.closed
    } catch OfflineStoreError.superseded {
      throw OfflineRefusal.superseded
    } catch OfflineStoreError.removed {
      throw OfflineRefusal.superseded
    } catch OfflineStoreError.overBudget {
      throw OfflineRefusal.budget
    } catch OfflineStoreError.unavailable {
      throw OfflineRefusal.storage
    } catch is OfflineStoreError {
      throw OfflineRefusal.storage
    } catch let error as CocoaError {
      throw error.code == .fileWriteOutOfSpace ? OfflineRefusal.noSpace : OfflineRefusal.storage
    }
    throw OfflineRefusal.changed
  }

  static func policy(_ artifactID: String, backend: any OfflineBackend, clock: OfflineServerClock) async throws -> Policy {
    let terms = try await backend.offlineFacts(id: artifactID)
    clock.note(terms.serverTime)
    let list = try await backend.offlinePages(id: artifactID)
    return Policy(facts: terms.facts, offered: terms.offered, homeID: list.homeID, pages: list.pages)
  }

  private func attempt() async throws -> OfflineManifest? {
    let policy = try await Self.policy(artifactID, backend: backend, clock: clock)
    guard policy.offered else { throw OfflineRefusal.notOffered }
    if let refusal = policy.facts.refusal(now: device.now()), refusal != .noVersion { throw refusal }
    let space = try await backend.offlineSpace(id: artifactID)
    let index = space?.homeIsIndex == true ? space?.index : nil
    if index != nil, nested || kind == .automatic { throw OfflineRefusal.space }
    if index != nil, asksForSpaces { throw OfflineIsSpace() }
    let head = index == nil ? policy.facts.headVersion : nil
    guard index != nil || head != nil,
      let readerOrigin = ReaderOrigin.home(policy.facts.readerURL, shareID: policy.facts.shareID)
    else { throw OfflineRefusal.noVersion }
    guard policy.pages.count <= OfflineLimits.pages else { throw OfflineRefusal.tooLarge }
    var wanted = head.map { [(page: String?.none, title: policy.facts.title, version: $0)] } ?? []
    wanted += policy.pages.filter(\.savable).map { (page: Optional($0.id), title: $0.title, version: $0.version) }
    var whole = true
    if reach == .readPage {
      let held = Set(base?.documents.map(\.pageID) ?? []).union(read.map { [$0.pageID] } ?? [])
      whole = base?.isWhole == true && wanted.allSatisfy { held.contains($0.page) }
      wanted = wanted.filter { held.contains($0.page) }
      guard !wanted.isEmpty, read.map({ read in wanted.contains { $0.page == read.pageID } }) ?? true else {
        throw OfflineRefusal.changed
      }
    }
    var gaps: [OfflineGap: Int] = [:]
    let unsavable = policy.pages.filter { !$0.savable }.count
    if unsavable > 0, whole { gaps[.page] = unsavable }
    var shelf = OfflineResources(
      owner: OfflineOwner(artifactID: artifactID, share: policy.facts.shareID), origin: readerOrigin, scope: scope,
      capture: id, fetcher: fetcher, now: device.now(), library: scope.library(readerOrigin.absoluteString),
      total: total, budget: budget)
    var documents: [OfflineDocument] = []
    var reused: Set<String?> = []
    let sharing = base.map { $0.facts.sameSharing(as: policy.facts) } ?? false
    for want in wanted {
      try Task.checkCancellation()
      if sharing, let known = base?.document(pageID: want.page), keeps(known, version: want.version),
        known.entries.allSatisfy({ scope.read($0.sha256) != nil })
      {
        reused.insert(want.page)
        try shelf.count(known.entries)
        documents.append(
          OfflineDocument(
            pageID: known.pageID, title: want.title, version: known.version, html: known.html,
            resources: known.resources, gaps: known.gaps))
      } else {
        documents.append(
          try await capture(want.page, title: want.title, version: want.version, facts: policy.facts, shelf: &shelf))
      }
    }
    let copyID = OfflineStore.newCopyID()
    let aliases = try await aliases(documents, policy: policy)
    func manifest(_ documents: [OfflineDocument], checkedAt: Date, facts: OfflineFacts) -> OfflineManifest {
      OfflineManifest(
        copyID: copyID, kind: kind, facts: facts, readerOrigin: readerOrigin.absoluteString, savedAt: checkedAt,
        checkedAt: checkedAt, documents: documents, gaps: gaps, homeID: policy.homeID, aliases: aliases,
        index: index, hasEveryPage: kind == .automatic && whole ? true : nil,
        settledMembers: index.flatMap { base?.settledMembers(in: $0) })
    }
    let draft = manifest(documents, checkedAt: device.now(), facts: policy.facts)
    var diagnosed: [OfflineDocument] = []
    for document in documents {
      try Task.checkCancellation()
      if reused.contains(document.pageID) {
        diagnosed.append(document)
        continue
      }
      guard let content = scope.content(draft, pageID: document.pageID, capture: id) else {
        throw OfflineStoreError.closed
      }
      diagnosed.append(try document.diagnosed(await replay(content)))
    }
    let confirmed = try await Self.policy(artifactID, backend: backend, clock: clock)
    guard confirmed.offered else { throw OfflineRefusal.notOffered }
    if let refusal = draft.refusal(confirmed.facts, now: device.now()) { throw refusal }
    guard confirmed == policy else { return nil }
    try Task.checkCancellation()
    let final = manifest(diagnosed, checkedAt: device.now(), facts: confirmed.facts)
    guard final.size <= total else { throw OfflineRefusal.tooLarge }
    guard final.size <= budget ?? total else { throw OfflineRefusal.budget }
    if let base, sharing, !base.suspended, final.isLessComplete(than: base) {
      throw OfflineRefusal.lessComplete
    }
    try scope.commit(
      final, capture: id, replacing: base?.copyID, policy: self.policy,
      keepsComments: sharing && base?.suspended == false, fence: fence, terms: terms)
    return final
  }

  private func keeps(_ known: OfflineDocument, version: Int) -> Bool {
    guard let base else { return false }
    if let read, reach == .readPage { return known.pageID != read.pageID && !base.suspended && known.version <= version }
    guard reuse, known.version == version else { return false }
    if kind == .automatic, known.gaps[.unchecked] != nil { return false }
    return known.gaps.isEmpty || (base.kind == kind && (base.isWhole || reach == .readPage))
  }

  private func aliases(_ documents: [OfflineDocument], policy: Policy) async throws -> [String: String] {
    let listed = Set(documents.compactMap(\.pageID)).union([OfflineManifest.home, policy.homeID].compactMap { $0 })
    var refs: [String] = []
    for document in documents {
      guard let data = scope.read(document.html.sha256, capture: id) else { throw OfflineStoreError.closed }
      try Task.checkCancellation()
      refs += OfflineBytes.pageRefs(
        data, share: policy.facts.shareID, excluding: listed.union(refs), limit: OfflineLimits.aliases - refs.count)
      if refs.count >= OfflineLimits.aliases { break }
    }
    var found: [String: String] = [:]
    for ref in refs {
      try Task.checkCancellation()
      do {
        switch try await backend.linkedPage(artifactID: artifactID, ref: ref) {
        case .home: found[ref] = OfflineManifest.home
        case .page(let target) where listed.contains(target): found[ref] = target
        case .page, .missing: continue
        }
      } catch APIError.unauthorized {
        throw OfflineFailure.unreadable
      } catch APIError.rateLimited(let seconds) {
        throw OfflineFailure.rateLimited(seconds)
      } catch APIError.transport {
        throw OfflineFailure.unavailable
      } catch {
        continue
      }
    }
    return found
  }

  private func capture(
    _ pageID: String?, title: String, version: Int, facts: OfflineFacts, shelf: inout OfflineResources
  ) async throws -> OfflineDocument {
    let code: String
    do {
      code = try await backend.plainEmbedCode(artifactID: artifactID, version: version, pageID: pageID)
    } catch APIError.server(let status, _, _) where (400..<500).contains(status) {
      throw OfflineRefusal.reader
    }
    guard
      let url = ArtifactReading.embedURL(
        readerURL: facts.readerURL, version: version, pageID: pageID, code: EmbedCode(code: code, purpose: .embed))
    else { throw OfflineRefusal.reader }
    let response: OfflineResponse
    do {
      response = try await fetcher.fetch(
        OfflineRequest(url: url, limit: OfflineLimits.document, types: ["text/html"]))
    } catch OfflineFetchError.tooLarge {
      throw OfflineRefusal.tooLarge
    } catch is OfflineFetchError {
      throw OfflineRefusal.reader
    }
    try OfflineResources.requireAnswer(response.status)
    guard response.status == 200, Self.isSandboxed(response.policy) else { throw OfflineRefusal.reader }
    let cleaned = try OfflineBytes.cleaned(response.data, code: code, owner: shelf.owner)
    let sha256 = try scope.stage(cleaned.data, capture: id)
    let path = OfflinePath.document(share: facts.shareID, pageID: pageID, version: version)
    let scan = OfflineBytes.scan(cleaned.data, share: facts.shareID, readerHost: shelf.host)
    let html = OfflineEntry(path: path, sha256: sha256, type: "text/html", size: cleaned.data.count)
    try shelf.count([html])
    let collected = try await shelf.collect(scan, tokens: cleaned.tokens)
    return OfflineDocument(
      pageID: pageID, title: title, version: version, html: html,
      resources: collected.entries, gaps: collected.gaps)
  }

  static func isSandboxed(_ policy: String) -> Bool {
    for directive in policy.split(separator: ";") {
      let words = directive.split(whereSeparator: \.isWhitespace).map { $0.lowercased() }
      if words.first == "sandbox" { return !words.contains("allow-same-origin") }
    }
    return false
  }
}

enum OfflinePath {
  static func document(share: String, pageID: String?, version: Int) -> String {
    let page = pageID.map { "/pages/\($0)" } ?? ""
    return "/p/\(share)\(page)/v/\(version)/embed"
  }
}

extension OfflineManifest {
  func isLessComplete(than base: OfflineManifest) -> Bool {
    if base.kind == .manual { return isPartial && !base.isPartial && follows(base) }
    return base.documents.contains { old in
      guard let next = document(pageID: old.pageID) else { return false }
      return old.gaps.isEmpty && !next.gaps.isEmpty && next.version >= old.version
    }
  }

  func follows(_ base: OfflineManifest) -> Bool {
    (base.index == nil || index != nil) && base.documents.allSatisfy { old in
      guard let next = document(pageID: old.pageID) else { return false }
      return next.version >= old.version
    }
  }
}

extension OfflineDocument {
  func diagnosed(_ outcome: OfflineReplayOutcome) throws -> OfflineDocument {
    var found = gaps
    switch outcome {
    case .complete: return self
    case .missing(let count): found[.script] = count
    case .unfinished: found[.unchecked] = 1
    case .unsafe: throw OfflineRefusal.protection
    }
    return OfflineDocument(
      pageID: pageID, title: title, version: version, html: html, resources: resources, gaps: found)
  }
}

struct OfflineResources {
  let owner: OfflineOwner
  let origin: URL
  let scope: OfflineScope
  let capture: String
  let fetcher: any OfflineFetching
  let now: Date
  let library: [String: OfflineEntry]
  let total: Int
  let budget: Int?
  private var known: [OfflineResource: Outcome] = [:]
  private var credentials: [OfflineResource: String] = [:]
  private var counted: [String: Int] = [:]
  private var imageBytes = 0

  private enum Outcome {
    case saved(OfflineEntry, OfflineScan)
    case gap(OfflineGap)
  }

  init(
    owner: OfflineOwner, origin: URL, scope: OfflineScope, capture: String, fetcher: any OfflineFetching, now: Date,
    library: [String: OfflineEntry], total: Int, budget: Int?
  ) {
    self.owner = owner
    self.origin = origin
    self.scope = scope
    self.capture = capture
    self.fetcher = fetcher
    self.now = now
    self.library = library
    self.total = total
    self.budget = budget
  }

  var host: String {
    let components = URLComponents(url: origin, resolvingAgainstBaseURL: false)
    let host = components?.host ?? ""
    return components?.port.map { "\(host):\($0)" } ?? host
  }

  static func requireAnswer(_ status: Int) throws {
    if status == 429 { throw OfflineFailure.rateLimited(nil) }
    if status >= 500 || status == 408 { throw OfflineFailure.unavailable }
  }

  mutating func count(_ entries: [OfflineEntry]) throws {
    for entry in entries { counted[entry.sha256] = entry.size }
    let bytes = counted.values.reduce(0, +)
    guard bytes <= total else { throw OfflineRefusal.tooLarge }
    guard bytes <= budget ?? total else { throw OfflineRefusal.budget }
  }

  mutating func collect(
    _ scan: OfflineScan, tokens: [OfflineResource: String]
  ) async throws -> (entries: [OfflineEntry], gaps: [OfflineGap: Int]) {
    credentials.merge(tokens, uniquingKeysWith: { _, new in new })
    var entries: [OfflineEntry] = []
    var gaps: [OfflineGap: Int] = [:]
    if scan.unsupported > 0 { gaps[.resource] = scan.unsupported }
    var queue = scan.resources
    var queued = Set(queue)
    while !queue.isEmpty {
      let resource = queue.removeFirst()
      guard queued.count <= OfflineLimits.resources else { throw OfflineRefusal.tooLarge }
      try Task.checkCancellation()
      switch try await fetch(resource) {
      case .saved(let entry, let nested):
        entries.append(entry)
        try count([entry])
        if nested.unsupported > 0 { gaps[.resource, default: 0] += nested.unsupported }
        for next in nested.resources where queued.insert(next).inserted { queue.append(next) }
      case .gap(let gap):
        gaps[gap, default: 0] += 1
      }
    }
    return (entries, gaps)
  }

  private mutating func fetch(_ resource: OfflineResource) async throws -> Outcome {
    if let outcome = known[resource] { return outcome }
    let stored = try reused(resource)
    let outcome: Outcome
    if let stored { outcome = stored } else { outcome = try await download(resource) }
    if case .gap = outcome, case .asset = resource, credentials[resource] == nil { return outcome }
    known[resource] = outcome
    return outcome
  }

  private mutating func reused(_ resource: OfflineResource) throws -> Outcome? {
    guard let entry = library[resource.path], let fetchedAt = entry.fetchedAt else { return nil }
    switch resource {
    case .asset(_, let sha256):
      guard entry.sha256 == sha256 else { return nil }
    case .library, .font:
      guard (0..<OfflineLimits.libraryAge).contains(now.timeIntervalSince(fetchedAt)) else { return nil }
    case .designSheet:
      return nil
    }
    guard let data = scope.read(entry.sha256) else { return nil }
    if case .asset = resource {
      guard imageBytes + data.count <= OfflineLimits.images else { return .gap(.size) }
      imageBytes += data.count
    }
    return .saved(entry, try nested(resource, data: data, type: entry.type))
  }

  private func nested(_ resource: OfflineResource, data: Data, type: String) throws -> OfflineScan {
    guard resource.isText else { return OfflineScan() }
    return OfflineBytes.scan(
      data, share: owner.share, readerHost: host, sheetAt: type == "text/css" ? resource.path : "")
  }

  private mutating func download(_ resource: OfflineResource) async throws -> Outcome {
    guard var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else { throw OfflineRefusal.reader }
    components.percentEncodedPath = resource.path
    if case .asset = resource, let token = credentials[resource] {
      components.percentEncodedQueryItems = [URLQueryItem(name: "t", value: token)]
    }
    guard let url = components.url else { throw OfflineRefusal.reader }
    let response: OfflineResponse
    do {
      response = try await fetcher.fetch(
        OfflineRequest(url: url, limit: OfflineLimits.resource, types: Self.types(resource)))
    } catch OfflineFetchError.tooLarge {
      return .gap(.size)
    } catch OfflineFetchError.type(let type) {
      guard case .asset = resource else { return .gap(.resource) }
      return .gap(type.hasPrefix("video/") || type.hasPrefix("audio/") ? .media : .attachment)
    }
    try Self.requireAnswer(response.status)
    guard response.status == 200 else { return .gap(.resource) }
    var data = response.data
    if case .asset(_, let sha256) = resource {
      guard OfflineStore.sha256(data) == sha256 else { return .gap(.resource) }
      guard imageBytes + data.count <= OfflineLimits.images else { return .gap(.size) }
      imageBytes += data.count
    }
    if resource.isText {
      let cleaned = try OfflineBytes.cleaned(data, code: nil, owner: owner)
      data = cleaned.data
      credentials.merge(cleaned.tokens, uniquingKeysWith: { _, new in new })
    } else {
      try OfflineBytes.screen(data)
    }
    let scan = try nested(resource, data: data, type: response.type)
    let sha256 = try scope.stage(data, capture: capture)
    return .saved(
      OfflineEntry(path: resource.path, sha256: sha256, type: response.type, size: data.count, fetchedAt: now), scan)
  }

  private static func types(_ resource: OfflineResource) -> Set<String> {
    switch resource {
    case .library: ["application/javascript", "text/javascript", "text/css"]
    case .font(let name): name.hasSuffix(".css") ? ["text/css"] : ["font/woff2"]
    case .designSheet: ["text/css"]
    case .asset: ["image/png", "image/jpeg", "image/gif", "image/webp"]
    }
  }
}

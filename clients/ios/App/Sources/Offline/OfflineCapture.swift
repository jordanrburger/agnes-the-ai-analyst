import Foundation

enum OfflineLimits {
  static let document = 16 * 1024 * 1024
  static let resource = 25 * 1024 * 1024
  static let images = 50 * 1024 * 1024
  static let pages = 200
  static let resources = 500
  static let freeSpace: Int64 = 500 * 1024 * 1024
}

struct OfflineDevice: Sendable {
  var now: @Sendable () -> Date
  var hasPasscode: @Sendable () -> Bool
  var freeBytes: @Sendable () -> Int64?
}

typealias OfflineReplay = @MainActor (OfflineContent) async -> OfflineReplayOutcome

enum OfflineReplayOutcome: Equatable, Sendable {
  case complete
  case missing(Int)
  case unfinished
  case unsafe
}

struct OfflineCapture {
  let artifactID: String
  let origin: String
  let kind: OfflineKind
  let base: OfflineManifest?
  let reuse: Bool
  let scope: OfflineScope
  let backend: any OfflineBackend
  let fetcher: any OfflineFetching
  let device: OfflineDevice
  let replay: OfflineReplay
  let id = UUID().uuidString

  struct Policy: Equatable {
    let facts: OfflineFacts
    let pages: [OfflinePageRef]
  }

  func run() async throws -> OfflineManifest {
    defer { scope.dropStage(id) }
    guard device.hasPasscode() else { throw OfflineRefusal.noPasscode }
    if let free = device.freeBytes(), free < OfflineLimits.freeSpace { throw OfflineRefusal.noSpace }
    do {
      for _ in 0..<2 {
        if let manifest = try await attempt() { return manifest }
      }
    } catch OfflineStoreError.closed {
      throw OfflineFailure.closed
    } catch OfflineStoreError.changed {
      throw OfflineFailure.closed
    } catch is OfflineStoreError {
      throw OfflineRefusal.storage
    } catch let error as CocoaError {
      throw error.code == .fileWriteOutOfSpace ? OfflineRefusal.noSpace : OfflineRefusal.storage
    }
    throw OfflineRefusal.changed
  }

  static func policy(_ artifactID: String, backend: any OfflineBackend) async throws -> Policy {
    let facts = try await backend.offlineFacts(id: artifactID)
    return Policy(facts: facts, pages: try await backend.offlinePages(id: artifactID))
  }

  private func attempt() async throws -> OfflineManifest? {
    let policy = try await Self.policy(artifactID, backend: backend)
    if let refusal = policy.facts.refusal(now: device.now()) { throw refusal }
    guard let head = policy.facts.headVersion,
      let readerOrigin = ReaderOrigin.home(policy.facts.readerURL, shareID: policy.facts.shareID)
    else { throw OfflineRefusal.noVersion }
    if try await backend.spaceHomeIsIndex(id: artifactID) { throw OfflineRefusal.space }
    guard policy.pages.count <= OfflineLimits.pages else { throw OfflineRefusal.tooLarge }
    var gaps: [OfflineGap: Int] = [:]
    let unsavable = policy.pages.filter { !$0.savable }.count
    if unsavable > 0 { gaps[.page] = unsavable }
    var wanted = [(page: String?.none, title: policy.facts.title, version: head)]
    wanted += policy.pages.filter(\.savable).map { (page: Optional($0.id), title: $0.title, version: $0.version) }
    var shelf = OfflineResources(
      share: policy.facts.shareID, origin: readerOrigin, scope: scope, capture: id, fetcher: fetcher)
    var documents: [OfflineDocument] = []
    var reused: Set<String?> = []
    let sharing = base.map { $0.facts.sameSharing(as: policy.facts) } ?? false
    for want in wanted {
      try Task.checkCancellation()
      if reuse, sharing, let known = base?.document(pageID: want.page), known.version == want.version,
        known.entries.allSatisfy({ scope.read($0.sha256) != nil })
      {
        reused.insert(want.page)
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
    func manifest(_ documents: [OfflineDocument], checkedAt: Date, facts: OfflineFacts) -> OfflineManifest {
      OfflineManifest(
        copyID: copyID, kind: kind, facts: facts, readerOrigin: readerOrigin.absoluteString, savedAt: checkedAt,
        checkedAt: checkedAt, documents: documents, gaps: gaps)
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
    let confirmed = try await Self.policy(artifactID, backend: backend)
    if let refusal = confirmed.facts.refusal(now: device.now()) { throw refusal }
    guard confirmed == policy else { return nil }
    try Task.checkCancellation()
    let final = manifest(diagnosed, checkedAt: device.now(), facts: confirmed.facts)
    try scope.commit(final, capture: id, replacing: base?.copyID)
    return final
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
    let cleaned = try OfflineBytes.cleaned(response.data, code: code)
    let sha256 = try scope.stage(cleaned.data, capture: id)
    let path = OfflinePath.document(share: facts.shareID, pageID: pageID, version: version)
    let scan = OfflineBytes.scan(cleaned.data, share: facts.shareID, readerHost: shelf.host)
    let collected = try await shelf.collect(scan, tokens: cleaned.tokens)
    return OfflineDocument(
      pageID: pageID, title: title, version: version,
      html: OfflineEntry(path: path, sha256: sha256, type: "text/html", size: cleaned.data.count),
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
  let share: String
  let origin: URL
  let scope: OfflineScope
  let capture: String
  let fetcher: any OfflineFetching
  private var known: [OfflineResource: Outcome] = [:]
  private var imageBytes = 0

  private enum Outcome {
    case saved(OfflineEntry, OfflineScan)
    case gap(OfflineGap)
  }

  init(share: String, origin: URL, scope: OfflineScope, capture: String, fetcher: any OfflineFetching) {
    self.share = share
    self.origin = origin
    self.scope = scope
    self.capture = capture
    self.fetcher = fetcher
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

  mutating func collect(
    _ scan: OfflineScan, tokens: [String: String]
  ) async throws -> (entries: [OfflineEntry], gaps: [OfflineGap: Int]) {
    var entries: [OfflineEntry] = []
    var gaps: [OfflineGap: Int] = [:]
    if scan.unsupported > 0 { gaps[.resource] = scan.unsupported }
    var queue = scan.resources
    var queued = Set(queue)
    while !queue.isEmpty {
      let resource = queue.removeFirst()
      guard queued.count <= OfflineLimits.resources else { throw OfflineRefusal.tooLarge }
      try Task.checkCancellation()
      switch try await fetch(resource, tokens: tokens) {
      case .saved(let entry, let nested):
        entries.append(entry)
        if nested.unsupported > 0 { gaps[.resource, default: 0] += nested.unsupported }
        for next in nested.resources where queued.insert(next).inserted { queue.append(next) }
      case .gap(let gap):
        gaps[gap, default: 0] += 1
      }
    }
    return (entries, gaps)
  }

  private mutating func fetch(_ resource: OfflineResource, tokens: [String: String]) async throws -> Outcome {
    if let outcome = known[resource] { return outcome }
    let outcome = try await download(resource, tokens: tokens)
    if case .gap = outcome, case .asset(_, let sha256) = resource, tokens[sha256] == nil { return outcome }
    known[resource] = outcome
    return outcome
  }

  private mutating func download(_ resource: OfflineResource, tokens: [String: String]) async throws -> Outcome {
    guard var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else { throw OfflineRefusal.reader }
    components.percentEncodedPath = resource.path
    if case .asset(_, let sha256) = resource, let token = tokens[sha256] {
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
    var nested = OfflineScan()
    if case .asset(_, let sha256) = resource {
      guard OfflineStore.sha256(data) == sha256 else { return .gap(.resource) }
      guard imageBytes + data.count <= OfflineLimits.images else { return .gap(.size) }
      imageBytes += data.count
    } else if resource.isText {
      data = try OfflineBytes.cleaned(data, code: nil).data
      nested = OfflineBytes.scan(
        data, share: share, readerHost: host, sheetAt: response.type == "text/css" ? resource.path : nil)
    }
    let sha256 = try scope.stage(data, capture: capture)
    return .saved(
      OfflineEntry(path: resource.path, sha256: sha256, type: response.type, size: data.count), nested)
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

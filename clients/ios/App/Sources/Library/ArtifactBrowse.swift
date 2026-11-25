import Foundation
import Observation

struct BrowsePath: Equatable {
  private(set) var path: [ScreenRoute] = []
  private(set) var list: [ScreenRoute] = []
  private(set) var wide = false
  private var kept: [ScreenRoute]?

  var hasReader: Bool { path.contains { $0.reader != nil } }

  func shows(_ artifactID: String) -> Bool { path.contains { $0.reader?.id == artifactID } }

  var spaceBeside: String? {
    guard wide, case .space(let route) = list.last else { return nil }
    return route.id
  }

  mutating func setPath(_ next: [ScreenRoute]) {
    let returned = next.count < path.count && !next.contains { $0.reader != nil }
    path = next
    guard !wide else { return }
    if let kept, returned {
      path = kept
      self.kept = nil
    } else if !hasReader {
      kept = nil
    }
    if kept == nil { list = Self.lists(path) }
  }

  mutating func setList(_ next: [ScreenRoute]) {
    guard wide else { return setPath(next) }
    list = Self.lists(next)
  }

  mutating func open(_ route: ScreenRoute) {
    guard wide else {
      kept = nil
      path.append(route)
      list = Self.lists(path)
      return
    }
    if route.isListOnly {
      list.append(route)
    } else if case .space(let space) = route {
      if !list.contains(where: { $0.reader?.id == space.id }) { list.append(route) }
      path = list
    } else {
      path = list + [route]
    }
  }

  mutating func fold(wide next: Bool) {
    guard next != wide else { return }
    wide = next
    if next {
      if let kept { list = kept }
      kept = nil
    } else if hasReader {
      kept = list == Self.lists(path) ? nil : list
    } else {
      path = list
    }
  }

  private static func lists(_ path: [ScreenRoute]) -> [ScreenRoute] { path.prefix { $0.isList }.map { $0 } }
}

@MainActor
@Observable
final class OpenedHere {
  private var entries: [String: [String: RecentEntry]] = [:]

  func note(_ id: String, title: String, isSpace: Bool, origin: String, at date: Date = Date()) {
    entries[origin, default: [:]][id] = RecentEntry(id: id, title: title, openedAt: date, isSpace: isSpace)
  }

  func list(_ origin: String) -> [RecentEntry] { entries[origin].map { Array($0.values) } ?? [] }

  func clear() { entries = [:] }
}

protocol ArtifactsBackend: Sendable {
  func artifacts(_ query: ArtifactQuery, offset: Int, limit: Int) async throws -> ArtifactListPage
  func artifactFacets(_ query: ArtifactQuery) async throws -> ArtifactFacets
  func recentArtifacts(cursor: String?) async throws -> RecentPage
  func spacesOffered() async throws -> Bool?
}

@MainActor
@Observable
final class ArtifactListModel {
  enum Phase: Equatable {
    case loading
    case loaded
    case failed(String)
  }

  static let pageSize = 50
  static let sharedPageSize = 200
  static let filled = 20
  static let pagesPerLoad = 5

  private(set) var rows: [ArtifactSummary] = []
  private(set) var phase: Phase = .loading
  private(set) var loadingMore = false
  private(set) var refreshing = false
  private(set) var unreachable = false
  private(set) var refreshFailure: String?
  private(set) var moreFailure: String?
  private(set) var degraded = false
  private(set) var partial = false
  private(set) var loadedAt: Date?
  private(set) var query = ArtifactQuery()
  private var total = 0
  private var nextOffset = 0
  private var generation = 0

  var hasMore: Bool { nextOffset < total }
  var place: Int { nextOffset }

  func shows(_ query: ArtifactQuery) -> Bool { phase == .loaded && self.query == query && refreshFailure == nil }

  func reload(api: any ArtifactsBackend, query: ArtifactQuery, onUnauthorized: () -> Void) async {
    generation += 1
    let current = generation
    loadingMore = false
    refreshFailure = nil
    if rows.isEmpty || phase != .loaded { phase = .loading } else { refreshing = true }
    defer { if current == generation { refreshing = false } }
    do {
      let found = try await fill(api: api, query: query, from: 0)
      guard current == generation, !Task.isCancelled else { return }
      unreachable = false
      self.query = query
      rows = found.rows
      total = found.total
      nextOffset = found.next
      degraded = found.degraded
      partial = found.partial
      moreFailure = nil
      loadedAt = Date()
      phase = .loaded
    } catch {
      guard current == generation, !Task.isCancelled else { return }
      fail(error, query: query, onUnauthorized: onUnauthorized)
    }
  }

  func loadMore(api: any ArtifactsBackend, onUnauthorized: () -> Void) async {
    guard phase == .loaded, !refreshing, hasMore, !loadingMore else { return }
    let current = generation
    let offset = nextOffset
    loadingMore = true
    moreFailure = nil
    defer { if current == generation { loadingMore = false } }
    do {
      let found = try await fill(api: api, query: query, from: offset)
      guard current == generation, offset == nextOffset, !Task.isCancelled else { return }
      let known = Set(rows.map(\.id))
      rows += found.rows.filter { !known.contains($0.id) }
      total = found.total
      nextOffset = found.next
    } catch APIError.unauthorized {
      guard current == generation else { return }
      onUnauthorized()
    } catch {
      guard current == generation, !Task.isCancelled else { return }
      moreFailure = (error as? APIError ?? .transport("")).userMessage
    }
  }

  private struct Filled {
    var rows: [ArtifactSummary] = []
    var total = 0
    var next: Int
    var degraded = false
    var partial = false
  }

  private func fill(api: any ArtifactsBackend, query: ArtifactQuery, from offset: Int) async throws -> Filled {
    var out = Filled(next: offset)
    var seen: Set<String> = []
    let limit = query.view == .shared ? Self.sharedPageSize : Self.pageSize
    for _ in 0..<Self.pagesPerLoad {
      let page = try await api.artifacts(query, offset: out.next, limit: limit)
      out.rows += page.rows.filter { query.keeps($0) && seen.insert($0.id).inserted }
      out.next += page.received
      out.total = page.received == 0 ? out.next : page.total
      out.degraded = out.degraded || page.degraded
      out.partial = out.partial || page.partial
      if out.rows.count >= Self.filled || out.next >= out.total { break }
      try Task.checkCancellation()
    }
    return out
  }

  private func fail(_ error: Error, query: ArtifactQuery, onUnauthorized: () -> Void) {
    let apiError = error as? APIError ?? .transport(error.localizedDescription)
    if apiError == .unauthorized { return onUnauthorized() }
    if case .transport = apiError { unreachable = true } else { unreachable = false }
    if phase == .loaded, self.query == query {
      refreshFailure = apiError.userMessage
    } else {
      rows = []
      phase = .failed(apiError.userMessage)
    }
  }
}

@MainActor
@Observable
final class ArtifactHomeModel {
  static let spacePages = 5
  static let spacePageSize = 200

  private(set) var recent: [RecentEntry] = []
  private(set) var closed: Set<String> = []
  private(set) var recentAt: Date?
  private(set) var recentLoading = false
  private(set) var recentFailure: String?
  private(set) var recentCursor: String?
  private(set) var recentLoadingMore = false
  private(set) var spaces: [ArtifactSummary] = []
  private(set) var spacesAt: Date?
  private(set) var spacesLoading = false
  private(set) var spacesFailure: String?
  private var recentGeneration = 0
  private var spacesGeneration = 0

  func isStale(now: Date = Date()) -> Bool {
    [recentAt, spacesAt].contains { $0.map { now.timeIntervalSince($0) > 60 } ?? true }
  }

  func refresh(api: any ArtifactsBackend, onUnauthorized: @escaping @MainActor () -> Void) async {
    async let recents: Void = loadRecent(api: api, onUnauthorized: onUnauthorized)
    async let spaces: Void = loadSpaces(api: api, onUnauthorized: onUnauthorized)
    _ = await (recents, spaces)
  }

  func loadRecent(api: any ArtifactsBackend, onUnauthorized: @MainActor () -> Void) async {
    recentGeneration += 1
    let current = recentGeneration
    recentLoading = true
    recentLoadingMore = false
    defer { if current == recentGeneration { recentLoading = false } }
    do {
      let page = try await api.recentArtifacts(cursor: nil)
      guard current == recentGeneration, !Task.isCancelled else { return }
      recent = page.entries
      closed = page.closed
      recentCursor = page.cursor
      recentAt = Date()
      recentFailure = nil
    } catch APIError.unauthorized {
      guard current == recentGeneration else { return }
      onUnauthorized()
    } catch {
      guard current == recentGeneration, !Task.isCancelled else { return }
      let apiError = error as? APIError ?? .transport("")
      if case .server(let status, _, _) = apiError, status == 403 || status == 404 {
        recent = []
        closed = []
        recentCursor = nil
        recentAt = nil
        recentFailure = nil
      } else {
        recentFailure = apiError.userMessage
      }
    }
  }

  func loadMoreRecent(api: any ArtifactsBackend, onUnauthorized: @MainActor () -> Void) async {
    guard let cursor = recentCursor, !recentLoading, !recentLoadingMore else { return }
    let current = recentGeneration
    recentLoadingMore = true
    defer { if current == recentGeneration { recentLoadingMore = false } }
    do {
      let page = try await api.recentArtifacts(cursor: cursor)
      guard current == recentGeneration, !Task.isCancelled else { return }
      let known = Set(recent.map(\.id))
      recent += page.entries.filter { !known.contains($0.id) }
      closed.formUnion(page.closed)
      recentCursor = page.cursor == cursor ? nil : page.cursor
    } catch APIError.unauthorized {
      guard current == recentGeneration else { return }
      onUnauthorized()
    } catch {
      guard current == recentGeneration, !Task.isCancelled else { return }
      recentFailure = (error as? APIError ?? .transport("")).userMessage
    }
  }

  func loadSpaces(api: any ArtifactsBackend, onUnauthorized: @MainActor () -> Void) async {
    spacesGeneration += 1
    let current = spacesGeneration
    spacesLoading = true
    defer { if current == spacesGeneration { spacesLoading = false } }
    do {
      async let answer = api.spacesOffered()
      var found: [ArtifactSummary] = []
      var seen: Set<String> = []
      var offset = 0
      for _ in 0..<Self.spacePages {
        let page = try await api.artifacts(
          ArtifactQuery(onlySpaces: true), offset: offset, limit: Self.spacePageSize)
        let spaces = page.rows.filter { $0.isSpace && seen.insert($0.id).inserted }
        found += spaces
        offset += page.received
        if page.received == 0 || offset >= page.total || spaces.isEmpty { break }
      }
      let offered = (try? await answer) ?? nil
      guard current == spacesGeneration, !Task.isCancelled else { return }
      spaces = offered == false ? [] : found
      spacesAt = Date()
      spacesFailure = nil
    } catch APIError.unauthorized {
      guard current == spacesGeneration else { return }
      onUnauthorized()
    } catch {
      guard current == spacesGeneration, !Task.isCancelled else { return }
      spacesFailure = (error as? APIError ?? .transport("")).userMessage
    }
  }
}

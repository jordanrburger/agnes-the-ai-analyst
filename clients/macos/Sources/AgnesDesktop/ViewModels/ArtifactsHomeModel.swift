import AgnesCore
import Foundation

public enum ArtifactsHomeLayout: String, CaseIterable, Identifiable, Sendable {
  case grid
  case list

  public var id: String { rawValue }
}

public enum ArtifactsHomePhase: Equatable, Sendable {
  case loading
  case loaded
  case failed(RemoteFailure)
}

@MainActor
public final class ArtifactsHomeModel: ObservableObject {
  public static let pageSize = 48
  public static let recentLimit = 12
  public static let spaceTiles = 8
  public static let allSpacesLimit = 200
  public static let hiddenPagesPerLoad = 5
  public static let refreshLimit = 200
  public static let searchDebounceSeconds: TimeInterval = 0.3
  static let layoutKey = "agnesArtifactsLayout"

  @Published public private(set) var query = RemoteArtifactQuery()
  @Published public var searchTerm = ""
  @Published public private(set) var rows: [RemoteArtifactRow] = []
  @Published public private(set) var total = 0
  @Published public private(set) var phase: ArtifactsHomePhase = .loading
  @Published public private(set) var resets = 0
  @Published public private(set) var isRefreshing = false
  @Published public private(set) var isLoadingMore = false
  @Published public private(set) var moreFailed = false
  @Published public private(set) var recent: [RemoteRecentEntry] = []
  @Published public private(set) var spaces: [RemoteArtifactRow] = []
  @Published public private(set) var allSpaces: [RemoteArtifactRow] = []
  @Published public private(set) var allSpacesPhase: ArtifactsHomePhase = .loading
  @Published public private(set) var spacesEnabled = false
  @Published public private(set) var facets: RemoteArtifactFacets?
  @Published public var layout: ArtifactsHomeLayout {
    didSet { defaults.set(layout.rawValue, forKey: Self.layoutKey) }
  }

  public var clientProvider: (@MainActor () -> AgnesRESTClient?)?
  public var onRESTError: (@MainActor (Error, String) -> Void)?

  private let defaults: any AppDefaultsProviding
  private var generation = 0
  private var spacesGeneration = 0
  private var nextOffset = 0
  private var visibleOffset = 0
  private var loadedAt: Date?
  private var loadedProfile: String?
  private var searchDebounce: Task<Void, Never>?

  init(defaults: any AppDefaultsProviding = UserDefaults.standard) {
    self.defaults = defaults
    layout = defaults.string(forKey: Self.layoutKey).flatMap(ArtifactsHomeLayout.init(rawValue:)) ?? .grid
  }

  public var hasMore: Bool { nextOffset < total }

  public var changedIDs: Set<String> { Set(recent.filter(\.changed).map(\.id)) }

  public var showsShelves: Bool { !query.narrowed && query.scope == .all }

  public func client() -> AgnesRESTClient? { clientProvider?() }

  public func ensureLoaded() async {
    let profile = client()?.account.profile
    if phase == .loaded, profile == loadedProfile, let loadedAt,
      Date().timeIntervalSince(loadedAt) < RefreshCoordinator.visibleRefreshInterval
    {
      return
    }
    await reload()
  }

  public func refreshInBackground() async {
    guard phase == .loaded, !isRefreshing, !isLoadingMore, visibleOffset <= Self.refreshLimit, let client = client(),
      loadedProfile == client.account.profile
    else { return }
    await reload(keepingRange: true)
  }

  public func reload(keepingRange: Bool = false) async {
    guard let client = client() else {
      generation += 1
      isRefreshing = false
      isLoadingMore = false
      phase = .failed(.signIn)
      return
    }
    generation += 1
    let current = generation
    isLoadingMore = false
    moreFailed = false
    let asked = query
    let wantsShelves = showsShelves
    let limit = keepingRange ? min(max(Self.pageSize, visibleOffset), Self.refreshLimit) : Self.pageSize
    if phase == .loaded, loadedProfile == client.account.profile {
      isRefreshing = true
    } else {
      phase = .loading
    }
    defer { if current == generation { isRefreshing = false } }
    async let list = Self.capture { try await client.artifacts(query: asked.listItems(offset: 0, limit: limit)) }
    async let counted = Self.capture { try await client.artifactFacets(query: asked.facetItems) }
    async let shelves = loadShelves(client, wanted: wantsShelves)
    let listed = await list
    let facetsResult = await counted
    let shelf = await shelves
    guard current == generation, isCurrent(client) else { return }
    switch listed {
    case .success(let page):
      rows = page.rows.filter(asked.keeps)
      total = page.total
      nextOffset = page.received
      visibleOffset = rows.isEmpty ? 0 : page.received
      moreFailed = false
      loadedProfile = client.account.profile
      loadedAt = Date()
      phase = .loaded
      if rows.isEmpty, hasMore {
        await loadMore()
        guard current == generation else { return }
      }
    case .failure(let error):
      guard !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
      if phase != .loaded || loadedProfile != client.account.profile { phase = .failed(RemoteFailure.of(error)) }
    }
    if case .success(let fresh) = facetsResult { facets = fresh }
    if let shelf {
      recent = shelf.recent
      spaces = shelf.spaces
      spacesEnabled = shelf.enabled
    }
  }

  private struct Shelves: Sendable {
    let recent: [RemoteRecentEntry]
    let spaces: [RemoteArtifactRow]
    let enabled: Bool
  }

  private nonisolated func loadShelves(_ client: AgnesRESTClient, wanted: Bool) async -> Shelves? {
    guard wanted else { return nil }
    async let recent = Self.capture { try await client.recentArtifacts(limit: Self.recentLimit) }
    async let facts = Self.capture { try await client.artifactsPageData() }
    let enabled = (try? await facts.get())?.spaceReaderEnabled ?? false
    var spaces: [RemoteArtifactRow] = []
    if enabled {
      let spaceQuery = RemoteArtifactQuery(onlySpaces: true)
      spaces = (try? await client.artifacts(query: spaceQuery.listItems(offset: 0, limit: Self.spaceTiles)).rows) ?? []
    }
    return Shelves(recent: (try? await recent.get())?.entries ?? [], spaces: spaces, enabled: enabled)
  }

  public func loadMore() async {
    guard hasMore, !isLoadingMore, phase == .loaded, let client = client(), isCurrent(client) else { return }
    let current = generation
    let asked = query
    let offset = nextOffset
    isLoadingMore = true
    moreFailed = false
    defer { if current == generation { isLoadingMore = false } }
    do {
      var from = offset
      var fetched = 0
      while true {
        let page = try await client.artifacts(query: asked.listItems(offset: from, limit: Self.pageSize))
        guard current == generation, isCurrent(client) else { return }
        let known = Set(rows.map(\.id))
        let fresh = page.rows.filter { asked.keeps($0) && !known.contains($0.id) }
        rows += fresh
        nextOffset = from + page.received
        if !fresh.isEmpty { visibleOffset = nextOffset }
        total = page.received == 0 ? nextOffset : page.total
        from = nextOffset
        fetched += 1
        guard fresh.isEmpty, hasMore, fetched < Self.hiddenPagesPerLoad else { break }
      }
    } catch {
      guard current == generation, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
      moreFailed = true
    }
  }

  public func loadAllSpaces() async {
    spacesGeneration += 1
    let current = spacesGeneration
    guard let client = client() else {
      allSpacesPhase = .failed(.signIn)
      return
    }
    allSpacesPhase = .loading
    do {
      let spaceQuery = RemoteArtifactQuery(sort: .title, onlySpaces: true)
      var collected: [RemoteArtifactRow] = []
      var known = Set<String>()
      var offset = 0
      while true {
        let page = try await client.artifacts(query: spaceQuery.listItems(offset: offset, limit: Self.allSpacesLimit))
        guard current == spacesGeneration, isCurrent(client) else { return }
        for row in page.rows where known.insert(row.id).inserted { collected.append(row) }
        offset += page.received
        guard page.received > 0, offset < page.total else { break }
      }
      allSpaces = collected
      allSpacesPhase = .loaded
    } catch {
      guard current == spacesGeneration, !(error is CancellationError) else { return }
      onRESTError?(error, client.account.profile)
      allSpacesPhase = .failed(RemoteFailure.of(error))
    }
  }

  public func setScope(_ scope: RemoteArtifactScope) async {
    guard query.scope != scope else { return }
    query.scope = scope
    await reload()
  }

  public func setSort(_ sort: RemoteArtifactSort) async {
    guard query.sort != sort else { return }
    query.sort = sort
    await reload()
  }

  public func setFilter(_ kind: RemoteFilterKind, _ value: RemoteFilterValue?) async {
    guard query.filters[kind] != value else { return }
    query.filters[kind] = value
    await reload()
  }

  public func clearFilters() async {
    searchDebounce?.cancel()
    searchTerm = ""
    query = RemoteArtifactQuery(scope: query.scope, sort: query.sort == .relevance ? .updated : query.sort)
    await reload()
  }

  public func searchTermChanged() {
    searchDebounce?.cancel()
    searchDebounce = Task { [weak self] in
      do {
        try await Task.sleep(nanoseconds: UInt64(Self.searchDebounceSeconds * 1_000_000_000))
      } catch {
        return
      }
      guard let self else { return }
      let next = RemoteArtifactQuery(
        scope: self.query.scope, term: self.searchTerm, sort: self.query.sort, filters: self.query.filters)
      guard next != self.query else { return }
      self.query = next
      await self.reload()
    }
  }

  public func choices(_ kind: RemoteFilterKind) -> [RemoteFacetChoice] {
    switch kind {
    case .space: facets?.spaces ?? []
    case .owner: facets?.owners ?? []
    case .label: facets?.myLabels ?? []
    case .tag: facets?.topics ?? []
    case .status:
      [
        RemoteFacetChoice(id: "draft", title: Vocabulary.artifactsStatusDraft, count: facets?.statusCounts["draft"]),
        RemoteFacetChoice(id: "final", title: Vocabulary.artifactsStatusFinal, count: facets?.statusCounts["final"]),
      ]
    case .data:
      [
        RemoteFacetChoice(id: "true", title: Vocabulary.artifactsDataLive, count: nil),
        RemoteFacetChoice(id: "false", title: Vocabulary.artifactsDataStatic, count: nil),
      ]
    }
  }

  private func isCurrent(_ client: AgnesRESTClient) -> Bool {
    clientProvider?()?.account == client.account
  }

  public func cancelLoads() {
    searchDebounce?.cancel()
    searchDebounce = nil
    generation += 1
    spacesGeneration += 1
    isRefreshing = false
    isLoadingMore = false
  }

  public func invalidate() {
    cancelLoads()
    resets += 1
    query = RemoteArtifactQuery()
    searchTerm = ""
    rows = []
    total = 0
    nextOffset = 0
    visibleOffset = 0
    phase = .loading
    moreFailed = false
    recent = []
    spaces = []
    allSpaces = []
    allSpacesPhase = .loading
    spacesEnabled = false
    facets = nil
    loadedAt = nil
    loadedProfile = nil
  }

  private nonisolated static func capture<T: Sendable>(
    _ body: @Sendable () async throws -> T
  ) async -> Result<T, any Error> {
    do {
      return .success(try await body())
    } catch {
      return .failure(error)
    }
  }
}

import Foundation

@MainActor
public final class ArtifactsModel: ObservableObject {
  public static let pageSize = 24
  public static let searchDebounceSeconds: TimeInterval = 0.3

  @Published public private(set) var availability: CLIFeatureAvailability = .unknown
  @Published public private(set) var view: ArtifactView = .all
  @Published public var searchTerm = ""
  @Published public private(set) var status: ArtifactStatusFilter = .any
  @Published public private(set) var sort: ArtifactSort = .updated
  @Published public private(set) var rows: [ArtifactRow] = []
  @Published public private(set) var total: Int?
  @Published public private(set) var viewCounts: [ArtifactView: Int] = [:]
  @Published public private(set) var hasLoaded = false
  @Published public private(set) var isLoading = false
  @Published public private(set) var isLoadingMore = false
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var isDisabledOnServer = false

  @Published public var presentedRow: ArtifactRow?
  @Published public private(set) var detail: ArtifactDetail?
  @Published public private(set) var versions: [ArtifactVersionRow] = []
  @Published public private(set) var comments: ArtifactComments?
  @Published public private(set) var detailError: String?
  @Published public private(set) var text: ArtifactText?
  @Published private(set) var textBlocks: [AgentMarkdownBlock] = []
  @Published public private(set) var isLoadingText = false
  @Published public private(set) var textError: String?
  @Published public private(set) var isPostingComment = false
  @Published public private(set) var commentError: String?
  @Published public private(set) var isChangingWatch = false
  @Published public private(set) var watchNeedsChannel = false
  @Published public private(set) var watchError: String?

  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?

  private struct LoadKey: Equatable {
    let epoch: Int
    let executable: URL
    let query: ArtifactQuery
  }

  private let cli: any AgnesCLIProviding
  private let probe: CLIFeatureProbe
  private let loads = OwnedLoad<LoadKey>()
  private var workspaceEpoch = 0
  private var listSequence = 0
  private var detailSequence = 0
  private var searchDebounce: Task<Void, Never>?

  public var lastLoadedAt: Date? { loads.lastCompletedAt }

  public init(cli: any AgnesCLIProviding = AgnesCLIClient(), probe: CLIFeatureProbe = .shared) {
    self.cli = cli
    self.probe = probe
  }

  public func query(offset: Int = 0) -> ArtifactQuery {
    ArtifactQuery(
      view: view, search: searchTerm.trimmingCharacters(in: .whitespacesAndNewlines),
      status: status, sort: sort, offset: offset, limit: Self.pageSize)
  }

  public var isNarrowed: Bool { query().isNarrowed }

  public var hasMore: Bool {
    guard let total else { return false }
    return rows.count < total
  }

  public var isEmptyCollection: Bool { hasLoaded && rows.isEmpty && !isNarrowed }

  @discardableResult
  public func probeAvailability(executable: URL) async -> CLIFeatureAvailability {
    let epoch = workspaceEpoch
    let result = await probe.availability(.artifacts, executable: executable, cli: cli)
    guard epoch == workspaceEpoch else { return availability }
    availability = result
    return result
  }

  public func ensureLoaded(executable: URL) async {
    await loads.run(
      loadKey(executable), mode: .ensure(maxAge: RefreshCoordinator.visibleRefreshInterval)
    ) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func refresh(executable: URL) async {
    await loads.run(loadKey(executable), mode: .replace) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func refreshSharingInFlight(executable: URL) async {
    await loads.run(loadKey(executable), mode: .share) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func setView(_ next: ArtifactView, executable: URL) async {
    guard view != next else { return }
    view = next
    await refresh(executable: executable)
  }

  public func setStatus(_ next: ArtifactStatusFilter, executable: URL) async {
    guard status != next else { return }
    status = next
    await refresh(executable: executable)
  }

  public func setSort(_ next: ArtifactSort, executable: URL) async {
    guard sort != next else { return }
    sort = next
    await refresh(executable: executable)
  }

  public func clearSearch(executable: URL) async {
    searchDebounce?.cancel()
    searchTerm = ""
    await refresh(executable: executable)
  }

  public func clearNarrowing(executable: URL) async {
    searchDebounce?.cancel()
    searchTerm = ""
    status = .any
    await refresh(executable: executable)
  }

  public func searchTermChanged(executable: URL) {
    searchDebounce?.cancel()
    searchDebounce = Task { [weak self] in
      do {
        try await Task.sleep(nanoseconds: UInt64(Self.searchDebounceSeconds * 1_000_000_000))
      } catch {
        return
      }
      await self?.refresh(executable: executable)
    }
  }

  private func loadKey(_ executable: URL) -> LoadKey {
    LoadKey(epoch: workspaceEpoch, executable: executable, query: query())
  }

  private func performRefresh(
    executable: URL, isCurrent: @escaping @MainActor () -> Bool
  ) async -> Bool {
    listSequence += 1
    let sequence = listSequence
    let requested = query()
    isLoading = true
    isLoadingMore = false
    defer { if sequence == listSequence { isLoading = false } }
    guard await probeAvailability(executable: executable) == .available else { return false }
    guard sequence == listSequence, isCurrent() else { return false }
    do {
      let page = try await cli.artifactList(executable: executable, query: requested)
      guard sequence == listSequence, isCurrent() else { return false }
      rows = page.rows
      total = page.total
      if !requested.isNarrowed { viewCounts[requested.view] = page.total }
      hasLoaded = true
      errorMessage = nil
      isDisabledOnServer = false
      return true
    } catch is CancellationError {
      return false
    } catch {
      guard sequence == listSequence, isCurrent() else { return false }
      apply(error)
      return false
    }
  }

  public func loadMore(executable: URL) async {
    guard hasMore, !isLoading, !isLoadingMore else { return }
    let sequence = listSequence
    let epoch = workspaceEpoch
    let requested = query(offset: rows.count)
    isLoadingMore = true
    defer { if sequence == listSequence { isLoadingMore = false } }
    do {
      let page = try await cli.artifactList(executable: executable, query: requested)
      guard sequence == listSequence, epoch == workspaceEpoch else { return }
      let known = Set(rows.map(\.id))
      rows += page.rows.filter { !known.contains($0.id) }
      total = page.rows.isEmpty ? rows.count : page.total
    } catch is CancellationError {
      return
    } catch {
      guard sequence == listSequence, epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  public func present(_ row: ArtifactRow, executable: URL) async {
    detailSequence += 1
    let sequence = detailSequence
    let epoch = workspaceEpoch
    presentedRow = row
    detail = nil
    versions = []
    comments = nil
    detailError = nil
    text = nil
    textBlocks = []
    textError = nil
    commentError = nil
    watchError = nil
    watchNeedsChannel = false
    let cli = self.cli
    do {
      async let shown = cli.artifactShow(executable: executable, id: row.id)
      async let listed = cli.artifactVersions(executable: executable, id: row.id)
      async let threads = cli.artifactComments(executable: executable, id: row.id)
      let (fresh, freshVersions, freshComments) = try await (shown, listed, threads)
      guard sequence == detailSequence, epoch == workspaceEpoch else { return }
      detail = fresh
      versions = freshVersions
      comments = freshComments
    } catch is CancellationError {
      return
    } catch {
      guard sequence == detailSequence, epoch == workspaceEpoch else { return }
      if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
        onAuthenticationFailure?(error)
      }
      detailError = error.localizedDescription
    }
  }

  public func dismissDetail() {
    detailSequence += 1
    presentedRow = nil
  }

  public func loadText(executable: URL) async {
    guard let row = presentedRow, !isLoadingText else { return }
    let sequence = detailSequence
    let epoch = workspaceEpoch
    isLoadingText = true
    textError = nil
    defer { isLoadingText = false }
    do {
      let fresh = try await cli.artifactText(executable: executable, id: row.id)
      let content = fresh.content
      let blocks = await Task.detached { AgentMarkdownParser.parse(content) }.value
      guard sequence == detailSequence, epoch == workspaceEpoch else { return }
      textBlocks = blocks
      text = fresh
    } catch is CancellationError {
      return
    } catch {
      guard sequence == detailSequence, epoch == workspaceEpoch else { return }
      textError = error.localizedDescription
    }
  }

  @discardableResult
  public func postComment(_ body: String, thread: String?, executable: URL) async -> Bool {
    let trimmed = body.trimmingCharacters(in: .whitespacesAndNewlines)
    guard let row = presentedRow, !trimmed.isEmpty, !isPostingComment else { return false }
    let sequence = detailSequence
    let epoch = workspaceEpoch
    isPostingComment = true
    commentError = nil
    defer { isPostingComment = false }
    do {
      try await cli.postArtifactComment(
        executable: executable, id: row.id, body: trimmed, thread: thread)
      let fresh = try await cli.artifactComments(executable: executable, id: row.id)
      guard sequence == detailSequence, epoch == workspaceEpoch else { return true }
      comments = fresh
      return true
    } catch {
      guard sequence == detailSequence, epoch == workspaceEpoch else { return false }
      commentError = error.localizedDescription
      return false
    }
  }

  public func toggleWatch(executable: URL) async {
    guard let row = presentedRow, !isChangingWatch else { return }
    let sequence = detailSequence
    let epoch = workspaceEpoch
    isChangingWatch = true
    watchError = nil
    watchNeedsChannel = false
    defer { isChangingWatch = false }
    do {
      if row.isWatched {
        for watchID in try await cli.artifactWatchIDs(executable: executable, id: row.id) {
          try await cli.unwatchArtifact(executable: executable, id: row.id, watchID: watchID)
        }
      } else {
        guard
          let channel = try await cli.artifactDefaultWatchChannel(executable: executable)
        else {
          guard sequence == detailSequence, epoch == workspaceEpoch else { return }
          watchNeedsChannel = true
          return
        }
        try await cli.watchArtifact(executable: executable, id: row.id, channelID: channel)
      }
      guard sequence == detailSequence, epoch == workspaceEpoch else { return }
      setWatched(row.id, !row.isWatched)
      loads.markStale()
      viewCounts[.watching] = nil
      if view == .watching { await refresh(executable: executable) }
    } catch {
      guard sequence == detailSequence, epoch == workspaceEpoch else { return }
      watchError = error.localizedDescription
    }
  }

  private func setWatched(_ id: String, _ watched: Bool) {
    if let index = rows.firstIndex(where: { $0.id == id }) { rows[index].isWatched = watched }
    if presentedRow?.id == id { presentedRow?.isWatched = watched }
  }

  private func apply(_ error: Error) {
    if let cliError = error as? AgnesCLIError {
      if cliError.isAuthenticationFailure {
        onAuthenticationFailure?(error)
        return
      }
      if cliError.isCommandUnavailable {
        availability = .needsUpdate
        return
      }
    }
    if case AgnesCLIError.commandFailed(_, let stderr) = error,
      stderr.contains("HTTP 501") || stderr.contains("requires_postgres_backend")
    {
      isDisabledOnServer = true
      return
    }
    errorMessage = error.localizedDescription
  }

  public func cancelLoads() {
    searchDebounce?.cancel()
    searchDebounce = nil
    loads.cancel()
  }

  public func invalidate() {
    cancelLoads()
    workspaceEpoch += 1
    listSequence += 1
    detailSequence += 1
    availability = .unknown
    rows = []
    total = nil
    viewCounts = [:]
    hasLoaded = false
    isLoading = false
    isLoadingMore = false
    errorMessage = nil
    isDisabledOnServer = false
    presentedRow = nil
    detail = nil
    versions = []
    comments = nil
    detailError = nil
    text = nil
    textBlocks = []
    isLoadingText = false
    textError = nil
    isPostingComment = false
    commentError = nil
    isChangingWatch = false
    watchNeedsChannel = false
    watchError = nil
  }
}

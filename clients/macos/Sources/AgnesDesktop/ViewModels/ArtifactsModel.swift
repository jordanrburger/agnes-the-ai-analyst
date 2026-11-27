import AgnesCore
import Foundation

public enum ArtifactsListState: Equatable, Sendable {
  case needsUpdate
  case unavailable
  case loading
  case failed(String)
  case empty
  case rows
}

@MainActor
public final class ArtifactsModel: ObservableObject {
  public static let pageSize = 24
  public static let maxPageLimit = 200
  public static let searchDebounceSeconds: TimeInterval = 0.3

  @Published public private(set) var availability: CLIFeatureAvailability = .unknown
  @Published public private(set) var view: ArtifactView = .all
  @Published public var searchTerm = ""
  @Published public private(set) var status: ArtifactStatusFilter = .any
  @Published public private(set) var sort: ArtifactSort = .updated
  @Published public private(set) var rows: [ArtifactRow] = []
  @Published public private(set) var total: Int?
  @Published public private(set) var nextOffset = 0
  @Published public private(set) var viewCounts: [ArtifactView: Int] = [:]
  @Published public private(set) var hasLoaded = false
  @Published public private(set) var isLoading = false
  @Published public private(set) var isLoadingMore = false
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var isDisabledOnServer = false

  @Published public var presentedRow: ArtifactRow?
  @Published public private(set) var detail: ArtifactDetail?
  @Published public private(set) var detailError: String?
  @Published public private(set) var versions: [ArtifactVersionRow] = []
  @Published public private(set) var versionsLoaded = false
  @Published public private(set) var versionsError: String?
  @Published public private(set) var comments: ArtifactComments?
  @Published public private(set) var commentsError: String?
  @Published public private(set) var text: ArtifactText?
  @Published private(set) var textBlocks: [AgentMarkdownBlock] = []
  @Published private var textLoadingID: String?
  @Published public private(set) var textError: String?
  @Published public private(set) var isPostingComment = false
  @Published public private(set) var commentError: String?
  @Published public private(set) var commentsReloadFailed = false
  @Published public private(set) var isReloadingComments = false
  @Published public private(set) var isChangingWatch = false
  @Published public private(set) var isCheckingWatch = false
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
  private var showSequence = 0
  private var versionsSequence = 0
  private var commentsSequence = 0
  private var searchDebounce: Task<Void, Never>?
  private var loadedQuery: ArtifactQuery?
  private var reachedEnd = false
  private var awaitingFirstPage = false
  private var textTask: Task<Void, Never>?
  private var trustedReaderOrigin: WebLinkOpener.Origin?
  private var fetchClock = 0
  private var listTick = 0
  private var headTick = 0
  @Published private var reportedHeadVersion: Int?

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
    guard let total, !reachedEnd, !awaitingFirstPage else { return false }
    return nextOffset < total
  }

  public var listState: ArtifactsListState {
    if availability == .needsUpdate { return .needsUpdate }
    if isDisabledOnServer { return .unavailable }
    if rows.isEmpty, let errorMessage { return .failed(errorMessage) }
    if !hasLoaded { return .loading }
    return rows.isEmpty ? .empty : .rows
  }

  public var isLoadingText: Bool {
    guard let textLoadingID else { return false }
    return textLoadingID == presentedRow?.id
  }

  public var isEmptyCollection: Bool { listState == .empty && !isNarrowed }

  public var canComment: Bool { comments?.mayComment ?? false }

  public var linkReaderURL: String? {
    guard let url = detail?.url, let origin = WebLinkOpener.Origin(url),
      origin == trustedReaderOrigin
    else { return nil }
    return url
  }

  public var currentHeadVersion: Int? {
    reportedHeadVersion ?? detail?.headVersion ?? presentedRow?.headVersion
  }

  public var isTextStale: Bool {
    guard let shown = text?.version, let head = currentHeadVersion else { return false }
    return head != shown
  }

  private func nextTick() -> Int {
    fetchClock += 1
    return fetchClock
  }

  private func report(head: Int?, tick: Int) {
    guard let head, tick > headTick else { return }
    headTick = tick
    reportedHeadVersion = head
  }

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
    loads.cancel()
    listSequence += 1
    isLoading = false
    isLoadingMore = false
    awaitingFirstPage = query() != loadedQuery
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
    let tick = nextTick()
    let requested = query()
    let sameQuery = requested == loadedQuery
    let window = sameQuery ? max(Self.pageSize, nextOffset) : Self.pageSize
    if !sameQuery { awaitingFirstPage = true }
    isLoading = true
    isLoadingMore = false
    defer { if sequence == listSequence { isLoading = false } }
    guard await probeAvailability(executable: executable) == .available else { return false }
    guard sequence == listSequence, isCurrent() else { return false }
    do {
      var fresh: [ArtifactRow] = []
      var seen: Set<String> = []
      var consumed = 0
      var freshTotal = 0
      var ended = false
      while consumed < window {
        var chunk = requested
        chunk.offset = consumed
        chunk.limit = min(Self.maxPageLimit, window - consumed)
        let page = try await cli.artifactList(executable: executable, query: chunk)
        guard sequence == listSequence, isCurrent() else { return false }
        fresh += page.rows.filter { seen.insert($0.id).inserted }
        consumed += page.rows.count
        freshTotal = page.total
        if page.rows.count < chunk.limit {
          ended = page.rows.isEmpty
          break
        }
      }
      rows = fresh
      total = freshTotal
      nextOffset = consumed
      reachedEnd = ended
      awaitingFirstPage = false
      loadedQuery = requested
      if !requested.isNarrowed { viewCounts[requested.view] = freshTotal }
      hasLoaded = true
      errorMessage = nil
      isDisabledOnServer = false
      listTick = tick
      adoptReaderOrigin(from: fresh)
      absorb(fresh, tick: tick)
      return true
    } catch is CancellationError {
      return false
    } catch {
      guard sequence == listSequence, isCurrent() else { return false }
      if !sameQuery { clearRows() }
      apply(error)
      return false
    }
  }

  private func adoptReaderOrigin(from fresh: [ArtifactRow]) {
    let origins = Set(
      fresh.compactMap { WebLinkOpener.Origin($0.url) }.filter { $0.scheme == "https" })
    guard origins.count == 1, let origin = origins.first else { return }
    trustedReaderOrigin = origin
  }

  private func absorb(_ fresh: [ArtifactRow], tick: Int) {
    if trustedReaderOrigin == nil {
      trustedReaderOrigin = fresh.lazy.compactMap { WebLinkOpener.Origin($0.url) }
        .first { $0.scheme == "https" }
    }
    if let id = presentedRow?.id, let newer = fresh.first(where: { $0.id == id }) {
      presentedRow = newer
      report(head: newer.headVersion, tick: tick)
    }
  }

  private func clearRows() {
    rows = []
    total = nil
    nextOffset = 0
    reachedEnd = false
    awaitingFirstPage = false
    loadedQuery = nil
    hasLoaded = false
  }

  public func loadMore(executable: URL) async {
    guard hasMore, !isLoading, !isLoadingMore, var requested = loadedQuery, requested == query()
    else { return }
    requested.offset = nextOffset
    let sequence = listSequence
    let tick = nextTick()
    let epoch = workspaceEpoch
    isLoadingMore = true
    defer { if sequence == listSequence { isLoadingMore = false } }
    do {
      let page = try await cli.artifactList(executable: executable, query: requested)
      guard sequence == listSequence, epoch == workspaceEpoch else { return }
      let known = Set(rows.map(\.id))
      rows += page.rows.filter { !known.contains($0.id) }
      nextOffset += page.rows.count
      total = page.total
      reachedEnd = page.rows.isEmpty
      absorb(page.rows, tick: tick)
    } catch is CancellationError {
      return
    } catch {
      guard sequence == listSequence, epoch == workspaceEpoch else { return }
      apply(error)
    }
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

  public func present(_ row: ArtifactRow, executable: URL, checkingWatch: Bool = false) async {
    detailSequence += 1
    let sequence = detailSequence
    let epoch = workspaceEpoch
    cancelTextLoad()
    presentedRow = row
    detail = nil
    detailError = nil
    versions = []
    versionsLoaded = false
    versionsError = nil
    comments = nil
    commentsError = nil
    text = nil
    textBlocks = []
    textError = nil
    commentError = nil
    commentsReloadFailed = false
    isReloadingComments = false
    watchError = nil
    watchNeedsChannel = false
    isCheckingWatch = checkingWatch
    showSequence += 1
    versionsSequence += 1
    commentsSequence += 1
    let showRequest = showSequence
    let versionsRequest = versionsSequence
    let commentsRequest = commentsSequence
    reportedHeadVersion = row.headVersion
    headTick = listTick
    let tick = nextTick()
    let cli = self.cli
    let id = row.id
    await withTaskGroup(of: DetailPart.self) { group in
      group.addTask {
        .show(await Self.capture { try await cli.artifactShow(executable: executable, id: id) })
      }
      group.addTask {
        .versions(
          await Self.capture { try await cli.artifactVersions(executable: executable, id: id) })
      }
      group.addTask {
        .comments(
          await Self.capture { try await cli.artifactComments(executable: executable, id: id) })
      }
      if checkingWatch {
        group.addTask {
          .watch(await Self.capture { try await cli.artifactWatchIDs(executable: executable, id: id) })
        }
      }
      for await part in group {
        guard sequence == detailSequence, epoch == workspaceEpoch else { continue }
        switch part {
        case .show(let result):
          if showRequest == showSequence { applyDetail(result, tick: tick) }
        case .versions(let result):
          if versionsRequest == versionsSequence { applyVersions(result) }
        case .comments(let result):
          if commentsRequest == commentsSequence { applyComments(result, afterPost: false) }
        case .watch(let result):
          isCheckingWatch = false
          if case .success(let ids) = result, presentedRow?.id == id { presentedRow?.isWatched = !ids.isEmpty }
        }
      }
    }
  }

  private enum DetailPart: Sendable {
    case show(Result<ArtifactDetail, any Error>)
    case versions(Result<[ArtifactVersionRow], any Error>)
    case comments(Result<ArtifactComments, any Error>)
    case watch(Result<[String], any Error>)
  }

  public func reloadDetail(executable: URL) async {
    guard let row = presentedRow else { return }
    let sequence = detailSequence
    let epoch = workspaceEpoch
    showSequence += 1
    let request = showSequence
    let tick = nextTick()
    let cli = self.cli
    let result = await Self.capture { try await cli.artifactShow(executable: executable, id: row.id) }
    guard request == showSequence, sequence == detailSequence, epoch == workspaceEpoch else { return }
    applyDetail(result, tick: tick)
  }

  public func reloadVersions(executable: URL) async {
    guard let row = presentedRow else { return }
    let sequence = detailSequence
    let epoch = workspaceEpoch
    versionsSequence += 1
    let request = versionsSequence
    let cli = self.cli
    let result = await Self.capture {
      try await cli.artifactVersions(executable: executable, id: row.id)
    }
    guard request == versionsSequence, sequence == detailSequence, epoch == workspaceEpoch
    else { return }
    applyVersions(result)
  }

  public func reloadNewerVersion(executable: URL) async {
    await reloadDetail(executable: executable)
    await reloadVersions(executable: executable)
    await loadText(executable: executable)
  }

  private func applyDetail(_ result: Result<ArtifactDetail, any Error>, tick: Int) {
    switch result {
    case .success(let fresh):
      detail = fresh
      detailError = nil
      report(head: fresh.headVersion, tick: tick)
      if trustedReaderOrigin == nil, let origin = WebLinkOpener.Origin(fresh.url),
        origin.scheme == "https"
      {
        trustedReaderOrigin = origin
      }
    case .failure(let error):
      guard !(error is CancellationError) else { return }
      forwardAuthenticationFailure(error)
      detailError = error.localizedDescription
    }
  }

  private func applyVersions(_ result: Result<[ArtifactVersionRow], any Error>) {
    switch result {
    case .success(let fresh):
      versions = fresh
      versionsLoaded = true
      versionsError = nil
    case .failure(let error):
      guard !(error is CancellationError) else { return }
      forwardAuthenticationFailure(error)
      versionsError = error.localizedDescription
    }
  }

  private func applyComments(_ result: Result<ArtifactComments, any Error>, afterPost: Bool) {
    switch result {
    case .success(let fresh):
      comments = fresh
      commentsError = nil
      commentsReloadFailed = false
    case .failure(let error):
      guard !(error is CancellationError) else { return }
      forwardAuthenticationFailure(error)
      if afterPost {
        commentsReloadFailed = true
      } else {
        commentsError = error.localizedDescription
      }
    }
  }

  public func dismissDetail() {
    detailSequence += 1
    cancelTextLoad()
    presentedRow = nil
  }

  private func cancelTextLoad() {
    textTask?.cancel()
    textTask = nil
    textLoadingID = nil
  }

  public func loadText(executable: URL) async {
    guard let row = presentedRow else { return }
    if textLoadingID == row.id, let running = textTask {
      await running.value
      return
    }
    cancelTextLoad()
    let sequence = detailSequence
    let epoch = workspaceEpoch
    let id = row.id
    let cli = self.cli
    let tick = nextTick()
    textLoadingID = id
    textError = nil
    let task = Task { @MainActor [weak self] in
      do {
        let fresh = try await cli.artifactText(executable: executable, id: id)
        let content = fresh.content
        let blocks = await Task.detached { AgentMarkdownParser.parse(content) }.value
        guard let self, !Task.isCancelled, sequence == self.detailSequence,
          epoch == self.workspaceEpoch, self.presentedRow?.id == id
        else { return }
        self.textBlocks = blocks
        self.text = fresh
        self.report(head: fresh.version, tick: tick)
      } catch {
        guard let self, !Task.isCancelled, !(error is CancellationError),
          sequence == self.detailSequence, epoch == self.workspaceEpoch,
          self.presentedRow?.id == id
        else { return }
        self.forwardAuthenticationFailure(error)
        self.textError = error.localizedDescription
      }
    }
    textTask = task
    await task.value
    if textLoadingID == id, sequence == detailSequence {
      textLoadingID = nil
      textTask = nil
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
    } catch {
      guard sequence == detailSequence, epoch == workspaceEpoch else { return false }
      forwardAuthenticationFailure(error)
      commentError = error.localizedDescription
      return false
    }
    await loadComments(executable: executable, afterPost: true)
    return true
  }

  public func reloadComments(executable: URL) async {
    await loadComments(executable: executable, afterPost: false)
  }

  private func loadComments(executable: URL, afterPost: Bool) async {
    guard let row = presentedRow else { return }
    let sequence = detailSequence
    let epoch = workspaceEpoch
    commentsSequence += 1
    let request = commentsSequence
    isReloadingComments = true
    defer { if request == commentsSequence { isReloadingComments = false } }
    let cli = self.cli
    let result = await Self.capture {
      try await cli.artifactComments(executable: executable, id: row.id)
    }
    guard request == commentsSequence, sequence == detailSequence, epoch == workspaceEpoch
    else { return }
    applyComments(result, afterPost: afterPost || commentsReloadFailed)
  }

  public func toggleWatch(executable: URL) async {
    guard let row = presentedRow, !isChangingWatch, !isCheckingWatch else { return }
    let sequence = detailSequence
    let epoch = workspaceEpoch
    let wantsWatched = !row.isWatched
    isChangingWatch = true
    watchError = nil
    watchNeedsChannel = false
    defer { isChangingWatch = false }
    do {
      let existing = try await cli.artifactWatchIDs(executable: executable, id: row.id)
      if wantsWatched, existing.isEmpty {
        guard
          let channel = try await cli.artifactDefaultWatchChannel(executable: executable)
        else {
          guard sequence == detailSequence, epoch == workspaceEpoch else { return }
          watchNeedsChannel = true
          return
        }
        try await cli.watchArtifact(executable: executable, id: row.id, channelID: channel)
      } else if !wantsWatched {
        for watchID in existing {
          try await cli.unwatchArtifact(executable: executable, id: row.id, watchID: watchID)
        }
      }
      guard sequence == detailSequence, epoch == workspaceEpoch else { return }
      await watchChanged(row.id, watched: wantsWatched, executable: executable)
    } catch {
      guard sequence == detailSequence, epoch == workspaceEpoch else { return }
      forwardAuthenticationFailure(error)
      watchError = error.localizedDescription
      guard let current = try? await cli.artifactWatchIDs(executable: executable, id: row.id),
        sequence == detailSequence, epoch == workspaceEpoch
      else { return }
      await watchChanged(row.id, watched: !current.isEmpty, executable: executable)
    }
  }

  private func watchChanged(_ id: String, watched: Bool, executable: URL) async {
    if let index = rows.firstIndex(where: { $0.id == id }) { rows[index].isWatched = watched }
    if presentedRow?.id == id { presentedRow?.isWatched = watched }
    loads.markStale()
    viewCounts[.watching] = nil
    if view == .watching { await refresh(executable: executable) }
  }

  private func forwardAuthenticationFailure(_ error: Error) {
    if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
      onAuthenticationFailure?(error)
    }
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
    cancelTextLoad()
  }

  public func invalidate() {
    cancelLoads()
    workspaceEpoch += 1
    listSequence += 1
    detailSequence += 1
    showSequence += 1
    versionsSequence += 1
    commentsSequence += 1
    trustedReaderOrigin = nil
    reportedHeadVersion = nil
    headTick = 0
    listTick = 0
    availability = .unknown
    rows = []
    total = nil
    nextOffset = 0
    reachedEnd = false
    awaitingFirstPage = false
    loadedQuery = nil
    viewCounts = [:]
    hasLoaded = false
    isLoading = false
    isLoadingMore = false
    errorMessage = nil
    isDisabledOnServer = false
    presentedRow = nil
    detail = nil
    detailError = nil
    versions = []
    versionsLoaded = false
    versionsError = nil
    comments = nil
    commentsError = nil
    text = nil
    textBlocks = []
    textError = nil
    isPostingComment = false
    commentError = nil
    commentsReloadFailed = false
    isReloadingComments = false
    isChangingWatch = false
    isCheckingWatch = false
    watchNeedsChannel = false
    watchError = nil
  }
}

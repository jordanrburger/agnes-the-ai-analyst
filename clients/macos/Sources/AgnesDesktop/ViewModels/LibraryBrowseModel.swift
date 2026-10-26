import AgnesCore
import Foundation

/// The Library screen's state. Everything the toolbar exposes is a query
/// parameter, so the server (one model builder, spec principle 3) decides
/// what the list contains; the desktop never re-derives rows locally.
@MainActor
public final class LibraryBrowseModel: ObservableObject {
  /// What the Access column renders for a row (spec 3.3).
  public enum AccessCell: Equatable {
    case memberPill(String)
    case addButton(String)
    case locked(String)
  }

  /// One entry in the fixed, catalog-driven tab picker. Independent of
  /// whatever `tabs` a `--tab`-restricted response returns, so a response
  /// holding only one tab's data can never strand the reader on it.
  public struct TabOption: Identifiable, Equatable {
    public let key: String
    public let label: String
    public let count: Int
    public var id: String { key }
  }

  @Published public private(set) var model: LibraryModel?
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var needsCLIUpdate = false
  @Published public private(set) var isLoading = false
  @Published public private(set) var isMutating = false
  /// True while a `loadMore()` fetch for the current tab's next page is in
  /// flight — distinct from `isLoading`, which is the whole-page (re)load
  /// spinner.
  @Published public private(set) var isLoadingMore = false
  @Published public private(set) var detail: LibraryDetail?
  @Published public private(set) var detailError: String?
  @Published public var presentedRow: LibraryRow?
  @Published public var selectedTabKey = LibraryBrowseModel.knowledgeTabKey
  @Published public var searchTerm = ""
  @Published public private(set) var filters: Set<LibraryFilter> = []
  @Published public var sort: LibrarySort = .recentlyAdded
  @Published public private(set) var agentsUseItOnly = false
  @Published public var isGridView = false

  public static let knowledgeTabKey = "knowledge"
  public static let capabilitiesTabKey = "capabilities"
  /// One page is a whole tab's worth of rows for a normal account; paging
  /// past it uses `next_cursor`.
  public static let pageSize = 200
  /// How long the search field waits after the last keystroke before it
  /// re-queries the server (spec 3.3: "server-side through `library list
  /// --query`" — every keystroke would otherwise spawn its own CLI process).
  public static let searchDebounceSeconds: TimeInterval = 0.3

  /// Fired after any membership mutation, so Chat can refresh suggestions
  /// (spec 5.4) and the rail its counts (spec 3.9).
  public var onMembershipChanged: (@MainActor () -> Void)?
  /// Fired when a typed authentication error came back, so `AccountModel`
  /// can move every screen to the signed-out state (spec 3.8).
  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?

  private let cli: any AgnesCLIProviding
  /// Each `refresh` claims the next sequence number; a result is applied
  /// only when it is still the latest one requested, so an overlapping
  /// refresh's stale answer is discarded instead of racing the newer one
  /// for the last write.
  private var latestRefreshSequence = 0
  /// Which `loadMore()` owns `isLoadingMore`. A refresh supersedes an
  /// in-flight page fetch; it hands the flag back at once (bumping this),
  /// and the superseded fetch, no longer the owner, leaves it alone —
  /// before, it never cleared the flag at all, and Load more stayed
  /// disabled until the app restarted.
  private var loadMoreOwner = 0
  /// The section list last seen from a response with no `kind` filter
  /// applied, per tab — what the Filter menu's kind toggles render from,
  /// so applying one kind filter cannot erase the other kinds' entries
  /// (and the way back to "all kinds").
  private var lastUnfilteredSections: [String: [LibrarySection]] = [:]
  /// Bumped by `invalidate()`. A mutation, upload or detail fetch stamps
  /// it before its CLI call and applies nothing — no row, no error, no
  /// membership announcement — if it moved meanwhile.
  private var workspaceEpoch = 0
  /// Each `present(_:)` claims the next number; only the latest request may
  /// fill the detail sheet, so an older, slower answer cannot replace the
  /// row selected after it.
  private var latestDetailRequest = 0

  /// Kinds grouped under each tab (spec 3.3's own grouping), used to route
  /// `reveal(rowKey:)` to the right tab from the row key's kind alone —
  /// never from whatever tab the currently loaded (possibly restricted)
  /// page happens to contain.
  private static let capabilitiesKinds: Set<String> = ["skill", "plugin", "agent_template"]

  private struct LoadKey: Equatable {
    let epoch: Int
    let executable: URL
    let query: LibraryQuery
  }

  private let loads = OwnedLoad<LoadKey>()
  private var searchDebounce: Task<Void, Never>?

  public var lastLoadedAt: Date? { loads.lastCompletedAt }

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  /// The fixed two-segment tab picker: "Knowledge" and "Capabilities"
  /// always both appear, with counts from `counts.knowledge` /
  /// `counts.capabilities` — never derived from the (possibly
  /// `--tab`-restricted) `tabs` array in the current response.
  public var tabOptions: [TabOption] {
    [
      TabOption(
        key: Self.knowledgeTabKey, label: Vocabulary.libraryTabKnowledge,
        count: model?.counts.knowledge ?? 0),
      TabOption(
        key: Self.capabilitiesTabKey, label: Vocabulary.libraryTabCapabilities,
        count: model?.counts.capabilities ?? 0),
    ]
  }

  public var currentTab: LibraryTab? {
    model?.tabs.first { $0.key == selectedTabKey } ?? model?.tabs.first
  }

  /// The stable kind list the Filter menu's toggles render from — falls
  /// back to the current tab's own sections only before any unfiltered
  /// response has ever been seen.
  public var filterableSections: [LibrarySection] {
    lastUnfilteredSections[selectedTabKey] ?? currentTab?.sections ?? []
  }

  public var isEmpty: Bool {
    currentTab?.sections.allSatisfy { $0.rows.isEmpty } ?? true
  }

  /// "Your library is empty" only with no query and no filters; otherwise
  /// "Nothing matches these filters" (spec 3.3).
  public var emptyStateText: String {
    let filtered =
      !searchTerm.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      || !filters.isEmpty || agentsUseItOnly
    return filtered ? Vocabulary.libraryEmptyFiltered : Vocabulary.libraryEmpty
  }

  public static func cell(for access: LibraryAccess) -> AccessCell {
    if access.member {
      return .memberPill(access.label ?? Vocabulary.libraryAccessInStack)
    }
    if access.actions.add.available {
      return .addButton(access.actions.add.label ?? Vocabulary.libraryAccessAdd)
    }
    return .locked(
      access.actions.add.label ?? access.actions.remove.label ?? access.label
        ?? Vocabulary.libraryAccessLocked)
  }

  public func query() -> LibraryQuery {
    LibraryQuery(
      tab: selectedTabKey,
      query: searchTerm.trimmingCharacters(in: .whitespacesAndNewlines),
      filters: filters.sorted { $0.cliValue < $1.cliValue },
      sort: sort,
      inStack: agentsUseItOnly,
      limit: Self.pageSize)
  }

  /// Every call actually runs (no `guard !isLoading else { return }`
  /// dropping a request that arrived while another was in flight); a result
  /// is applied only if no later `refresh` has since been requested, so the
  /// latest query always wins and a superseded one is silently discarded
  /// rather than raced against it.
  public func refresh(executable: URL) async {
    await loads.run(loadKey(executable), mode: .replace) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func ensureLoaded(executable: URL) async {
    await loads.run(
      loadKey(executable), mode: .ensure(maxAge: RefreshCoordinator.visibleRefreshInterval)
    ) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func refreshSharingInFlight(executable: URL) async {
    await loads.run(loadKey(executable), mode: .share) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func searchTermChanged(executable: URL) {
    searchDebounce?.cancel()
    loads.cancel()
    latestRefreshSequence += 1
    isLoading = false
    releaseLoadMore()
    if let current = model { model = current.withNextCursor(nil) }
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
    latestRefreshSequence += 1
    let sequence = latestRefreshSequence
    releaseLoadMore()
    let requestedFilters = filters
    let requestedTab = selectedTabKey
    isLoading = true
    defer { if sequence == latestRefreshSequence { isLoading = false } }
    do {
      let result = try await cli.libraryList(executable: executable, query: query())
      guard sequence == latestRefreshSequence, isCurrent() else { return false }
      model = result
      errorMessage = nil
      needsCLIUpdate = false
      if !requestedFilters.contains(where: { if case .kind = $0 { return true }; return false }),
        let sections = result.tabs.first(where: { $0.key == requestedTab })?.sections
      {
        lastUnfilteredSections[requestedTab] = sections
      }
      return true
    } catch is CancellationError {
      return false
    } catch {
      guard sequence == latestRefreshSequence, isCurrent() else { return false }
      apply(error)
      return false
    }
  }

  /// Whether the current tab's response said there is more beyond this
  /// page — `library list`'s real `next_cursor`
  /// (`LibraryModel.nextCursor`), not a size heuristic.
  public var hasMoreRows: Bool { model?.nextCursor != nil }

  /// Fetches the current tab's next page (the same query, `--cursor
  /// <next_cursor>`) and appends each section's new rows to the ones
  /// already shown, rather than replacing the page — a `refresh()` (a new
  /// search term, filter, sort, or tab switch) is what starts over from
  /// page one. A superseded fetch (the query changed while this was in
  /// flight) is discarded, same discipline as `refresh()`.
  public func loadMore(executable: URL) async {
    guard let cursor = model?.nextCursor, !isLoadingMore, !isLoading else { return }
    latestRefreshSequence += 1
    let sequence = latestRefreshSequence
    var pageQuery = query()
    pageQuery.cursor = cursor
    loadMoreOwner += 1
    let owner = loadMoreOwner
    isLoadingMore = true
    defer { if owner == loadMoreOwner { isLoadingMore = false } }
    do {
      let page = try await cli.libraryList(executable: executable, query: pageQuery)
      guard sequence == latestRefreshSequence, let current = model else { return }
      model = current.replacingTabs(Self.merge(page: page.tabs, into: current.tabs))
        .withNextCursor(page.nextCursor)
    } catch is CancellationError {
      return
    } catch {
      guard sequence == latestRefreshSequence else { return }
      apply(error)
    }
  }

  /// Appends a later page to the rows already shown. The server lists only
  /// the sections (and tabs) that have rows on a given page, so a page can
  /// bring a section — or a tab — the earlier pages never had: those are
  /// appended after the known ones, in the page's own order, rather than
  /// dropped while the cursor moves past them.
  static func merge(page: [LibraryTab], into current: [LibraryTab]) -> [LibraryTab] {
    var merged = current.map { tab -> LibraryTab in
      guard let newTab = page.first(where: { $0.key == tab.key }) else { return tab }
      var sections = tab.sections.map { section -> LibrarySection in
        guard let newSection = newTab.sections.first(where: { $0.key == section.key })
        else { return section }
        return section.appending(rows: newSection.rows, total: newSection.total)
      }
      let known = Set(tab.sections.map(\.key))
      sections += newTab.sections.filter { !known.contains($0.key) }
      return LibraryTab(key: tab.key, label: tab.label, sections: sections)
    }
    let knownTabs = Set(current.map(\.key))
    merged += page.filter { !knownTabs.contains($0.key) }
    return merged
  }

  public func setTab(_ key: String, executable: URL) async {
    guard selectedTabKey != key else { return }
    selectedTabKey = key
    await refresh(executable: executable)
  }

  /// The server intersects every filter token (`app/library_model.py`'s
  /// per-row `all(_row_matches_filter(c, tok) for tok in query.filters)`,
  /// verified read-only) — two `kind=` tokens (a row has exactly one kind)
  /// or both `yours`/`shared` (disjoint ownership sets) can never match any
  /// row, always returning zero results. The web is a union WITHIN a facet
  /// and an intersection ACROSS facets
  /// (`app/web/static/js/filter_toolbar.js`), so the desktop mirrors that
  /// by making kind and ownership each single-select: choosing a new value
  /// in a facet clears any other value already selected in that SAME facet
  /// first; `not_added` is its own independent facet (a row's stack state
  /// has nothing to do with its kind or ownership) and is untouched. A kind
  /// token and an ownership token together are fine — they test different
  /// fields and never intersect to nothing — so both stay selectable at
  /// once: one kind token and one ownership token at a time.
  public func toggle(_ filter: LibraryFilter, executable: URL) async {
    if filters.contains(filter) {
      filters.remove(filter)
    } else {
      let facet = Self.facet(of: filter)
      filters = filters.filter { Self.facet(of: $0) != facet }
      filters.insert(filter)
    }
    await refresh(executable: executable)
  }

  private enum FilterFacet: Equatable {
    case kind
    case ownership
    case notAdded
  }

  private static func facet(of filter: LibraryFilter) -> FilterFacet {
    switch filter {
    case .kind: .kind
    case .yours, .shared: .ownership
    case .notAdded: .notAdded
    }
  }

  public func setAgentsUseItOnly(_ value: Bool, executable: URL) async {
    guard agentsUseItOnly != value else { return }
    agentsUseItOnly = value
    await refresh(executable: executable)
  }

  public func present(_ row: LibraryRow, executable: URL) async {
    latestDetailRequest += 1
    let request = latestDetailRequest
    let epoch = workspaceEpoch
    presentedRow = row
    detail = nil
    detailError = nil
    // Still this workspace, still the latest request, still the row on screen.
    func isCurrent() -> Bool {
      epoch == workspaceEpoch && request == latestDetailRequest && presentedRow?.key == row.key
    }
    do {
      let fetched = try await cli.libraryShow(executable: executable, kind: row.kind, id: row.id)
      guard isCurrent() else { return }
      detail = fetched
    } catch is CancellationError {
      return
    } catch {
      guard isCurrent() else { return }
      if (error as? AgnesCLIError)?.isCommandUnavailable == true {
        detailError = Vocabulary.desktopUpdateCLI
      } else {
        detailError = error.localizedDescription
      }
      onAuthenticationFailure(ifNeeded: error)
    }
  }

  public func dismissDetail() {
    presentedRow = nil
    detail = nil
    detailError = nil
  }

  public func add(_ row: LibraryRow, executable: URL) async {
    await mutate(row, executable: executable) {
      try await self.cli.libraryAdd(executable: executable, kind: row.kind, id: row.id)
    }
  }

  public func remove(_ row: LibraryRow, executable: URL) async {
    await mutate(row, executable: executable) {
      try await self.cli.libraryRemove(executable: executable, kind: row.kind, id: row.id)
    }
  }

  /// Library upload is not the chat upload: it stores the file as the user's
  /// artifact (spec 5.10). The returned row is a brand-new key by
  /// definition, so it is inserted into its kind's section rather than run
  /// through a replace-only splice that would silently drop it.
  public func upload(file: URL, executable: URL) async {
    guard !isMutating else { return }
    let epoch = workspaceEpoch
    isMutating = true
    defer { if epoch == workspaceEpoch { isMutating = false } }
    do {
      let row = try await cli.libraryUpload(executable: executable, file: file)
      guard epoch == workspaceEpoch else { return }
      upsert(row)
      loads.markStale()
      onMembershipChanged?()
    } catch {
      guard epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  /// Selects the tab owning `key`'s kind and presents its detail sheet — the
  /// landing spot for a native search-result open (spec 5.9, `AppModel.
  /// pendingLibraryRowKey`). The target tab is decided from the row key's
  /// kind, never from which tab the currently loaded (possibly
  /// `--tab`-restricted) page happens to contain, so a reveal for a row
  /// outside today's loaded tab still lands correctly.
  ///
  /// Returns whether the row was actually found and presented. A native hit
  /// can name a row this Library page never loaded — filtered out by the
  /// active filters, or simply not on the fetched page/cursor — and the
  /// caller (`LibraryView`) falls back to opening the browser destination
  /// `AppModel` already computed for that hit rather than leaving the
  /// reveal a silent no-op.
  @discardableResult
  public func reveal(rowKey key: String, executable: URL) async -> Bool {
    let kind = String(key.prefix(while: { $0 != ":" }))
    let targetTab = Self.capabilitiesKinds.contains(kind) ? Self.capabilitiesTabKey : Self.knowledgeTabKey
    if selectedTabKey != targetTab {
      selectedTabKey = targetTab
      await refresh(executable: executable)
    }
    guard let model else { return false }
    for tab in model.tabs {
      for section in tab.sections {
        guard let row = section.rows.first(where: { $0.key == key }) else { continue }
        await present(row, executable: executable)
        return true
      }
    }
    return false
  }

  /// Same gap as `AgentsBrowseModel`: bumps the sequence so
  /// an in-flight `refresh` from before a workspace switch is discarded as
  /// superseded when it lands, rather than publishing the OLD workspace's
  /// list under the new one (spec 3.9).
  private func releaseLoadMore() {
    loadMoreOwner += 1
    isLoadingMore = false
  }

  public func cancelLoads() {
    searchDebounce?.cancel()
    loads.cancel()
  }

  public func invalidate() {
    cancelLoads()
    latestRefreshSequence += 1
    isLoading = false
    releaseLoadMore()
    workspaceEpoch += 1
    latestDetailRequest += 1
    // The previous workspace's in-flight mutation no longer owns the lock.
    isMutating = false
    model = nil
    detail = nil
    presentedRow = nil
    detailError = nil
    errorMessage = nil
    needsCLIUpdate = false
    lastUnfilteredSections = [:]
  }

  private func mutate(
    _ row: LibraryRow, executable: URL, _ body: @escaping () async throws -> LibraryRow
  ) async {
    guard !isMutating else { return }
    let epoch = workspaceEpoch
    isMutating = true
    defer { if epoch == workspaceEpoch { isMutating = false } }
    do {
      let updated = try await body()
      guard epoch == workspaceEpoch else { return }
      upsert(updated)
      loads.markStale()
      if detail != nil, presentedRow?.key == row.key {
        await present(row, executable: executable)
      }
      guard epoch == workspaceEpoch else { return }
      onMembershipChanged?()
    } catch {
      guard epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  /// Splices the server's authoritative row back into the loaded page:
  /// replaces it in place if its key is already there, otherwise inserts it
  /// at the head of the section matching its `kind` so a mutation or upload
  /// never needs a whole re-fetch to be visible and can never invent a state
  /// the server did not report.
  private func upsert(_ row: LibraryRow) {
    guard let current = model else { return }
    var tabs = current.tabs
    for (tabIndex, tab) in tabs.enumerated() {
      for (sectionIndex, section) in tab.sections.enumerated() {
        guard let rowIndex = section.rows.firstIndex(where: { $0.key == row.key }) else {
          continue
        }
        var rows = tabs[tabIndex].sections[sectionIndex].rows
        rows[rowIndex] = row
        tabs[tabIndex] = tabs[tabIndex].replacingSection(at: sectionIndex, rows: rows)
        model = current.replacingTabs(tabs)
        return
      }
    }
    for (tabIndex, tab) in tabs.enumerated() {
      guard let sectionIndex = tab.sections.firstIndex(where: { $0.key == row.kind }) else {
        continue
      }
      var rows = tabs[tabIndex].sections[sectionIndex].rows
      rows.insert(row, at: 0)
      tabs[tabIndex] = tabs[tabIndex].replacingSection(
        at: sectionIndex, rows: rows, addingToTotal: 1)
      model = current.replacingTabs(tabs)
      return
    }
  }

  private func apply(_ error: Error) {
    if (error as? AgnesCLIError)?.isCommandUnavailable == true {
      needsCLIUpdate = true
      errorMessage = Vocabulary.desktopUpdateCLI
      return
    }
    needsCLIUpdate = false
    errorMessage = error.localizedDescription
    onAuthenticationFailure(ifNeeded: error)
  }

  private func onAuthenticationFailure(ifNeeded error: Error) {
    guard (error as? AgnesCLIError)?.isAuthenticationFailure == true else { return }
    onAuthenticationFailure?(error)
  }
}

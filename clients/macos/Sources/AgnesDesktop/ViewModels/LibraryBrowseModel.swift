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

  @Published public private(set) var model: LibraryModel?
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var needsCLIUpdate = false
  @Published public private(set) var isLoading = false
  @Published public private(set) var isMutating = false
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

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  public var currentTab: LibraryTab? {
    model?.tabs.first { $0.key == selectedTabKey } ?? model?.tabs.first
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

  public func refresh(executable: URL) async {
    guard !isLoading else { return }
    isLoading = true
    defer { isLoading = false }
    do {
      model = try await cli.libraryList(executable: executable, query: query())
      errorMessage = nil
      needsCLIUpdate = false
    } catch {
      apply(error)
    }
  }

  public func setTab(_ key: String, executable: URL) async {
    guard selectedTabKey != key else { return }
    selectedTabKey = key
    await refresh(executable: executable)
  }

  public func toggle(_ filter: LibraryFilter, executable: URL) async {
    if filters.contains(filter) {
      filters.remove(filter)
    } else {
      filters.insert(filter)
    }
    await refresh(executable: executable)
  }

  public func setAgentsUseItOnly(_ value: Bool, executable: URL) async {
    guard agentsUseItOnly != value else { return }
    agentsUseItOnly = value
    await refresh(executable: executable)
  }

  public func present(_ row: LibraryRow, executable: URL) async {
    presentedRow = row
    detail = nil
    detailError = nil
    do {
      detail = try await cli.libraryShow(executable: executable, kind: row.kind, id: row.id)
    } catch {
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
  /// artifact (spec 5.10). The new row is spliced in the same way a
  /// membership mutation's row is.
  public func upload(file: URL, executable: URL) async {
    guard !isMutating else { return }
    isMutating = true
    defer { isMutating = false }
    do {
      let row = try await cli.libraryUpload(executable: executable, file: file)
      replace(row)
      onMembershipChanged?()
    } catch {
      apply(error)
    }
  }

  /// Selects the tab containing `key` (if any) and presents its detail
  /// sheet — the landing spot for a native search-result open (spec 5.9,
  /// `AppModel.pendingLibraryRowKey`).
  public func reveal(rowKey key: String, executable: URL) async {
    guard let model else { return }
    for tab in model.tabs {
      for section in tab.sections {
        guard let row = section.rows.first(where: { $0.key == key }) else { continue }
        selectedTabKey = tab.key
        await present(row, executable: executable)
        return
      }
    }
  }

  public func invalidate() {
    model = nil
    detail = nil
    presentedRow = nil
    detailError = nil
    errorMessage = nil
    needsCLIUpdate = false
  }

  private func mutate(
    _ row: LibraryRow, executable: URL, _ body: @escaping () async throws -> LibraryRow
  ) async {
    guard !isMutating else { return }
    isMutating = true
    defer { isMutating = false }
    do {
      replace(try await body())
      if detail != nil, presentedRow?.key == row.key {
        await present(row, executable: executable)
      }
      onMembershipChanged?()
    } catch {
      apply(error)
    }
  }

  /// Splices the server's authoritative row back into the loaded page in
  /// place, so a mutation never needs a whole re-fetch to be visible and can
  /// never invent a state the server did not report.
  private func replace(_ row: LibraryRow) {
    guard let current = model else { return }
    var tabs = current.tabs
    for (tabIndex, tab) in tabs.enumerated() {
      for (sectionIndex, section) in tab.sections.enumerated() {
        guard let rowIndex = section.rows.firstIndex(where: { $0.key == row.key }) else {
          continue
        }
        var rows = section.rows
        rows[rowIndex] = row
        tabs[tabIndex] = tab.replacingSection(at: sectionIndex, rows: rows)
      }
    }
    model = current.replacingTabs(tabs)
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

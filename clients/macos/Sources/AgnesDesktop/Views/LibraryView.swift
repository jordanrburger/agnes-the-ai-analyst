import AppKit
import SwiftUI

/// The Library screen (spec 3.3): header, Definitions strip, toolbar
/// (search, Filter, Agents use it, sort, list/grid, + Add), the Knowledge
/// and Capabilities tabs with the web's sections and columns, and a detail
/// sheet. Replaces the old marketplace catalog screen (spec 6).
struct LibraryView: View {
  @ObservedObject var model: LibraryBrowseModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  @State private var searchTask: Task<Void, Never>?

  /// A `Picker`'s label is required by the initializer but has no visible
  /// text once `.labelsHidden()` is applied — kept as a named constant
  /// rather than an inline literal so the vocabulary literal-scan guard
  /// reads it as what it is (a required-but-invisible label), not
  /// undeclared user-facing copy.
  private static let hiddenPickerLabel = ""

  private var executable: URL? { app.executableURL }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        header
        definitionsStrip
        toolbar
        tabPicker
        content
      }
      .frame(maxWidth: 1220, alignment: .leading)
      .padding(28)
      .frame(maxWidth: .infinity)
    }
    .background(AgnesTheme.canvas)
    // Review fix round 1, Minor 15: keyed on the executable so a Library
    // appearance that beats `ContentView`'s bootstrap (executable still nil)
    // re-runs once it resolves, instead of loading nothing forever.
    // `onAuthenticationFailure` is assigned once, centrally, by
    // `ContentView` (Fix round 1, Minor 2) — not here too.
    .task(id: executable) {
      guard let executable else { return }
      await model.refresh(executable: executable)
      await consumePendingReveal(executable: executable)
    }
    // Review fix round 1, Important 3: a search result naming a Library row
    // while Library is already the open destination only changes this
    // value — the view itself is not re-created, so `.task` alone would
    // never see it land.
    .onChange(of: app.pendingLibraryRowKey) { _, newValue in
      guard newValue != nil, let executable else { return }
      Task { await consumePendingReveal(executable: executable) }
    }
    .onDisappear { searchTask?.cancel() }
    .sheet(
      isPresented: Binding(
        get: { model.presentedRow != nil },
        set: { isPresented in
          if !isPresented { model.dismissDetail() }
        }
      )
    ) {
      LibraryDetailSheet(model: model, app: app, account: account)
        .frame(minWidth: 640, idealWidth: 760, minHeight: 520, idealHeight: 640)
    }
  }

  private var header: some View {
    VStack(alignment: .leading, spacing: 6) {
      Text(Vocabulary.libraryTitle)
        .font(AgnesTheme.font(size: 27, weight: .bold, relativeTo: .largeTitle))
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.libraryLede)
        .font(AgnesTheme.font(size: 14, weight: .regular, relativeTo: .body))
        .foregroundStyle(AgnesTheme.textSecondary)
    }
  }

  @ViewBuilder
  private var definitionsStrip: some View {
    if let definitions = model.model?.definitions {
      HStack(spacing: AgnesTheme.compactSpacing) {
        Text(Vocabulary.libraryDefinitions)
          .font(AgnesTheme.font(size: 13, weight: .semibold, relativeTo: .body))
          .foregroundStyle(AgnesTheme.text)
        Text(
          Vocabulary.libraryDefinitionsCounts(
            semanticModels: definitions.semanticModels,
            metrics: definitions.metrics,
            glossaryTerms: definitions.glossaryTerms)
        )
        .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
        .foregroundStyle(AgnesTheme.textSecondary)
        Spacer(minLength: 0)
        Button {
          guard let path = definitions.browsePath else { return }
          WebLinkOpener.open(webUrl: account.webUrl, path: path)
        } label: {
          Text(Vocabulary.libraryBrowseDefinitions)
        }
        .buttonStyle(.plain)
        .foregroundStyle(AgnesTheme.action)
        .disabled(definitions.browsePath == nil)
      }
      .agnesCard(padding: 14)
    }
  }

  private var toolbar: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
      HStack(spacing: AgnesTheme.compactSpacing) {
        TextField(Vocabulary.librarySearchPlaceholder, text: $model.searchTerm)
          .textFieldStyle(.roundedBorder)
          .frame(maxWidth: 260)
          .onChange(of: model.searchTerm) { _, _ in scheduleDebouncedRefresh() }

        filterMenu
        agentsUseItToggle
        sortMenu
        viewToggle
        Spacer(minLength: 0)
        addMenu
      }
    }
  }

  private var filterMenu: some View {
    Menu {
      ForEach(model.filterableSections, id: \.key) { section in
        Toggle(
          section.label,
          isOn: Binding(
            get: { model.filters.contains(.kind(section.key)) },
            set: { _ in
              guard let executable else { return }
              Task { await model.toggle(.kind(section.key), executable: executable) }
            })
        )
      }
      Toggle(
        Vocabulary.libraryFilterNotAdded,
        isOn: Binding(
          get: { model.filters.contains(.notAdded) },
          set: { _ in
            guard let executable else { return }
            Task { await model.toggle(.notAdded, executable: executable) }
          })
      )
      // Final review, C2: the combined "Yours or shared" toggle sent a
      // token pair the server can never satisfy (its `all(...)` filter
      // predicate intersects, and `yours`/`shared` partition a disjoint
      // set) — two independent toggles instead, matching the two tokens
      // the server actually supports.
      Toggle(
        Vocabulary.libraryFilterYours,
        isOn: Binding(
          get: { model.filters.contains(.yours) },
          set: { _ in
            guard let executable else { return }
            Task { await model.toggle(.yours, executable: executable) }
          })
      )
      Toggle(
        Vocabulary.libraryFilterShared,
        isOn: Binding(
          get: { model.filters.contains(.shared) },
          set: { _ in
            guard let executable else { return }
            Task { await model.toggle(.shared, executable: executable) }
          })
      )
      Divider()
      Text(Vocabulary.libraryMoreFiltersOnTheWeb)
    } label: {
      Label(Vocabulary.libraryFilter, systemImage: "line.3.horizontal.decrease.circle")
    }
  }

  private var agentsUseItToggle: some View {
    Toggle(isOn: Binding(
      get: { model.agentsUseItOnly },
      set: { value in
        guard let executable else { return }
        Task { await model.setAgentsUseItOnly(value, executable: executable) }
      }
    )) {
      Text(Vocabulary.libraryAgentsUseItWithCount(count: model.model?.counts.inStack ?? 0))
    }
    .toggleStyle(.switch)
  }

  private var sortMenu: some View {
    Menu {
      ForEach(LibrarySort.allCases, id: \.self) { sort in
        Button(sort.label) {
          guard let executable else { return }
          model.sort = sort
          Task { await model.refresh(executable: executable) }
        }
      }
    } label: {
      Label(model.sort.label, systemImage: "arrow.up.arrow.down")
    }
  }

  private var viewToggle: some View {
    Picker(Self.hiddenPickerLabel, selection: $model.isGridView) {
      Label(Vocabulary.libraryViewTable, systemImage: "list.bullet").tag(false)
      Label(Vocabulary.libraryViewGrid, systemImage: "square.grid.2x2").tag(true)
    }
    .pickerStyle(.segmented)
    .labelsHidden()
    .frame(width: 96)
  }

  private var addMenu: some View {
    Menu {
      Button(Vocabulary.libraryUploadFile) { chooseUpload() }
      Divider()
      Button(Vocabulary.libraryBuildSkill) {
        WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.buildSkill)
      }
      Button(Vocabulary.libraryBuildPlugin) {
        WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.buildPlugin)
      }
      Button(Vocabulary.libraryBuildAgentTemplate) {
        WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.buildAgentTemplate)
      }
    } label: {
      Text(Vocabulary.libraryAddMenu)
    }
  }

  /// Review fix round 1, Critical 1: a fixed two-segment control from
  /// `model.tabOptions` (the catalog's "Knowledge"/"Capabilities" with
  /// `counts.knowledge`/`counts.capabilities`), never rebuilt from whichever
  /// tabs a `--tab`-restricted response happened to return — a restricted
  /// first load must not strand the reader with no way to reach the other
  /// tab.
  private var tabPicker: some View {
    Picker(Self.hiddenPickerLabel, selection: Binding(
      get: { model.selectedTabKey },
      set: { key in
        guard let executable else { return }
        Task { await model.setTab(key, executable: executable) }
      }
    )) {
      ForEach(model.tabOptions) { tab in
        Text(tabOptionTitle(tab)).tag(tab.key)
      }
    }
    .pickerStyle(.segmented)
    .labelsHidden()
    .frame(maxWidth: 360)
  }

  private func tabOptionTitle(_ tab: LibraryBrowseModel.TabOption) -> String {
    "\(tab.label) (\(tab.count))"
  }

  @ViewBuilder
  private var content: some View {
    if model.needsCLIUpdate {
      updateCLINotice
    } else if model.isLoading, model.model == nil {
      VStack(spacing: 14) {
        ProgressView().controlSize(.large)
      }
      .frame(maxWidth: .infinity, minHeight: 220)
    } else if let error = model.errorMessage, model.model == nil {
      // Review fix round 1, Important 5: a load failure (signed-out,
      // network, server error — anything that is not the missing-command
      // state above) must never read as "you own nothing".
      errorState(error)
    } else {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        // Task 8 carried fix (Task 4 review, N5); fix round 1, Minor 5:
        // hoisted above the `isEmpty` branch — a refresh failure while a
        // page is already loaded (the common case: the visible-timer or
        // foreground refresh) must never wipe it, INCLUDING when the
        // loaded page happens to be empty, which used to fall through to
        // the bare "your library is empty" state with no hint that the
        // fetch behind it had just failed.
        if let error = model.errorMessage {
          staleDataBanner(error)
        }
        if model.isEmpty {
          ContentUnavailableView(model.emptyStateText, systemImage: "tray")
            .frame(maxWidth: .infinity, minHeight: 220)
        } else {
          ForEach(model.currentTab?.sections ?? []) { section in
            sectionView(section)
          }
          // Deferred wave, B3: `hasMoreRows` reflects `library list`'s own
          // `next_cursor` — "Load more" fetches the current tab's next
          // page and appends it to every section shown.
          if model.hasMoreRows {
            HStack(spacing: AgnesTheme.compactSpacing) {
              if model.isLoadingMore {
                ProgressView().controlSize(.small)
              } else {
                Button(Vocabulary.libraryLoadMore) {
                  guard let executable else { return }
                  Task { await model.loadMore(executable: executable) }
                }
                .buttonStyle(.link)
                .font(.caption)
              }
            }
          }
        }
      }
    }
  }

  private func staleDataBanner(_ message: String) -> some View {
    HStack(alignment: .top, spacing: 10) {
      Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
      VStack(alignment: .leading, spacing: 2) {
        Text(Vocabulary.libraryLoadFailed)
          .font(.caption.weight(.semibold))
          .foregroundStyle(AgnesTheme.text)
        Text(message)
          .font(.caption)
          .foregroundStyle(AgnesTheme.textSecondary)
      }
      Spacer(minLength: 8)
    }
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
  }

  private var updateCLINotice: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(Vocabulary.desktopUpdateCLI)
        .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .body))
        .foregroundStyle(AgnesTheme.text)
    }
    .agnesCard(padding: 20)
  }

  private func errorState(_ message: String) -> some View {
    VStack(spacing: 12) {
      Text(Vocabulary.libraryLoadFailed)
        .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .body))
        .foregroundStyle(AgnesTheme.text)
      Text(message)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
      Button(Vocabulary.retryButton) {
        guard let executable else { return }
        Task { await model.refresh(executable: executable) }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
    }
    .frame(maxWidth: .infinity, minHeight: 220)
  }

  private func sectionView(_ section: LibrarySection) -> some View {
    VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
      HStack(alignment: .firstTextBaseline) {
        Text(section.label)
          .font(AgnesTheme.font(size: 16, weight: .semibold, relativeTo: .headline))
          .foregroundStyle(AgnesTheme.text)
        Text(section.total, format: .number)
          .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
          .foregroundStyle(AgnesTheme.textMuted)
      }
      if let lede = section.lede {
        Text(lede)
          .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
          .foregroundStyle(AgnesTheme.textSecondary)
      }

      if model.isGridView {
        gridRows(section.rows)
      } else {
        tableRows(section.rows)
      }
    }
    .agnesCard(padding: 16)
  }

  private var tableColumns: [GridItem] {
    [
      GridItem(.flexible(minimum: 220), alignment: .leading),
      GridItem(.fixed(140), alignment: .leading),
      GridItem(.fixed(120), alignment: .leading),
      GridItem(.fixed(160), alignment: .trailing),
    ]
  }

  private func tableRows(_ rows: [LibraryRow]) -> some View {
    VStack(alignment: .leading, spacing: 0) {
      LazyVGrid(columns: tableColumns, alignment: .leading, spacing: 10) {
        Text(Vocabulary.libraryColumnName).font(.caption.weight(.semibold))
          .foregroundStyle(AgnesTheme.textMuted)
        Text(Vocabulary.libraryColumnOwner).font(.caption.weight(.semibold))
          .foregroundStyle(AgnesTheme.textMuted)
        Text(Vocabulary.libraryColumnSharing).font(.caption.weight(.semibold))
          .foregroundStyle(AgnesTheme.textMuted)
        // The Access column is deliberately unlabelled visually (spec 3.3);
        // the catalog's "Access" text still reaches assistive technology.
        Color.clear.frame(height: 1).accessibilityLabel(Vocabulary.libraryColumnAccess)

        ForEach(rows) { row in
          nameCell(row)
          Text(row.owner.label)
            .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
            .foregroundStyle(AgnesTheme.textSecondary)
          Text(row.sharing.label)
            .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
            .foregroundStyle(AgnesTheme.textSecondary)
          accessCell(row)
        }
      }
    }
  }

  private func gridRows(_ rows: [LibraryRow]) -> some View {
    LazyVGrid(
      columns: [GridItem(.adaptive(minimum: 220, maximum: 320), spacing: 12)], spacing: 12
    ) {
      ForEach(rows) { row in
        VStack(alignment: .leading, spacing: 6) {
          nameCell(row)
          Text(row.owner.label).font(.caption).foregroundStyle(AgnesTheme.textMuted)
          Text(row.sharing.label).font(.caption).foregroundStyle(AgnesTheme.textMuted)
          accessCell(row)
        }
        .padding(12)
        .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
      }
    }
  }

  private func nameCell(_ row: LibraryRow) -> some View {
    Button {
      guard let executable else { return }
      Task { await model.present(row, executable: executable) }
    } label: {
      HStack(alignment: .top, spacing: AgnesTheme.compactSpacing) {
        // Spec 3.3: "Name (kind icon, title, description)"; an unrecognized
        // kind still renders, with a neutral glyph (review fix round 1,
        // Minor 9).
        Image(systemName: AgnesTheme.systemImage(forKind: row.kind))
          .foregroundStyle(AgnesTheme.kindColor(for: row.kind))
          .frame(width: 16)
        VStack(alignment: .leading, spacing: 2) {
          Text(row.name)
            .font(AgnesTheme.font(size: 13, weight: .medium, relativeTo: .body))
            .foregroundStyle(AgnesTheme.text)
          if let description = row.description {
            Text(description).font(.caption).foregroundStyle(AgnesTheme.textMuted).lineLimit(1)
          }
        }
      }
    }
    .buttonStyle(.plain)
    .contextMenu {
      if row.access.actions.remove.available {
        Button(row.access.actions.remove.label ?? Vocabulary.libraryAccessRemove, role: .destructive) {
          guard let executable else { return }
          Task { await model.remove(row, executable: executable) }
        }
      }
    }
  }

  @ViewBuilder
  private func accessCell(_ row: LibraryRow) -> some View {
    HStack(spacing: AgnesTheme.compactSpacing) {
      switch LibraryBrowseModel.cell(for: row.access) {
      case .memberPill(let text):
        Label(text, systemImage: "lock.fill")
          .font(.caption)
          .foregroundStyle(AgnesTheme.textSecondary)
      case .addButton(let text):
        Button(text) {
          guard let executable else { return }
          Task { await model.add(row, executable: executable) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(model.isMutating)
      case .locked(let text):
        Label(text, systemImage: "lock.fill")
          .font(.caption)
          .foregroundStyle(AgnesTheme.textMuted)
      }

      // Review fix round 1, Important 7: a visible overflow affordance —
      // the context menu above stays as a duplicate, but Remove must not be
      // discoverable only by right-click.
      if row.access.actions.remove.available {
        Menu {
          Button(row.access.actions.remove.label ?? Vocabulary.libraryAccessRemove, role: .destructive) {
            guard let executable else { return }
            Task { await model.remove(row, executable: executable) }
          }
        } label: {
          Image(systemName: "ellipsis.circle")
        }
        .menuStyle(.borderlessButton)
        .frame(width: 20)
        .disabled(model.isMutating)
        .accessibilityLabel(Vocabulary.desktopRowMoreActions)
      }
    }
  }

  private func scheduleDebouncedRefresh() {
    searchTask?.cancel()
    guard let executable else { return }
    searchTask = Task {
      try? await Task.sleep(
        nanoseconds: UInt64(LibraryBrowseModel.searchDebounceSeconds * 1_000_000_000))
      guard !Task.isCancelled else { return }
      await model.refresh(executable: executable)
    }
  }

  /// Consumes `app.pendingLibraryRowKey` exactly once, from whichever of
  /// `.task`/`.onChange` observes it first. Residual round, N5: when the
  /// reveal comes back empty-handed — the row was never on the loaded
  /// page — falls back to the browser destination `AppModel` staged for
  /// the same hit rather than leaving the search result a dead click.
  private func consumePendingReveal(executable: URL) async {
    guard let key = app.pendingLibraryRowKey else { return }
    app.pendingLibraryRowKey = nil
    let found = await model.reveal(rowKey: key, executable: executable)
    if found {
      app.discardPendingLibraryFallback()
    } else {
      app.openPendingLibraryFallback()
    }
  }

  private func chooseUpload() {
    let panel = NSOpenPanel()
    panel.title = Vocabulary.libraryUploadFile
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    guard panel.runModal() == .OK, let url = panel.url, let executable else { return }
    Task { await model.upload(file: url, executable: executable) }
  }
}

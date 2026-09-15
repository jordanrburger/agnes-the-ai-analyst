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
    .task {
      model.onAuthenticationFailure = { error in account.handle(error) }
      guard let executable else { return }
      await model.refresh(executable: executable)
      if let key = app.pendingLibraryRowKey {
        app.pendingLibraryRowKey = nil
        await model.reveal(rowKey: key, executable: executable)
      }
    }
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
        .font(.system(size: 27, weight: .bold))
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.libraryLede)
        .font(.system(size: 14))
        .foregroundStyle(AgnesTheme.textSecondary)
    }
  }

  @ViewBuilder
  private var definitionsStrip: some View {
    if let definitions = model.model?.definitions {
      HStack(spacing: AgnesTheme.compactSpacing) {
        Text(Vocabulary.libraryDefinitions)
          .font(.system(size: 13, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
        Text(
          Vocabulary.libraryDefinitionsCounts(
            semanticModels: definitions.semanticModels,
            metrics: definitions.metrics,
            glossaryTerms: definitions.glossaryTerms)
        )
        .font(.system(size: 13))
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
      ForEach(kindSections, id: \.key) { section in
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
      Toggle(
        Vocabulary.libraryFilterYoursOrShared,
        isOn: Binding(
          get: { model.filters.contains(.yoursOrShared) },
          set: { _ in
            guard let executable else { return }
            Task { await model.toggle(.yoursOrShared, executable: executable) }
          })
      )
      Divider()
      Text(Vocabulary.libraryMoreFiltersOnTheWeb)
    } label: {
      Label(Vocabulary.libraryFilter, systemImage: "line.3.horizontal.decrease.circle")
    }
  }

  private var kindSections: [LibrarySection] {
    model.currentTab?.sections ?? []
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

  private var tabPicker: some View {
    Picker(Self.hiddenPickerLabel, selection: Binding(
      get: { model.selectedTabKey },
      set: { key in
        guard let executable else { return }
        Task { await model.setTab(key, executable: executable) }
      }
    )) {
      ForEach(model.model?.tabs ?? []) { tab in
        Text(tab.label).tag(tab.key)
      }
    }
    .pickerStyle(.segmented)
    .labelsHidden()
    .frame(maxWidth: 360)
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
    } else if model.isEmpty {
      ContentUnavailableView(
        model.emptyStateText, systemImage: "tray",
        description: model.errorMessage.map(Text.init))
      .frame(maxWidth: .infinity, minHeight: 220)
    } else {
      ForEach(kindSections) { section in
        sectionView(section)
      }
    }
  }

  private var updateCLINotice: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(Vocabulary.desktopUpdateCLI)
        .font(.system(size: 14, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
    }
    .agnesCard(padding: 20)
  }

  private func sectionView(_ section: LibrarySection) -> some View {
    VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
      HStack(alignment: .firstTextBaseline) {
        Text(section.label)
          .font(.system(size: 16, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
        Text(section.total, format: .number)
          .font(.system(size: 13))
          .foregroundStyle(AgnesTheme.textMuted)
      }
      if let lede = section.lede {
        Text(lede)
          .font(.system(size: 13))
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
          Text(row.owner.label).font(.system(size: 13)).foregroundStyle(AgnesTheme.textSecondary)
          Text(row.sharing.label).font(.system(size: 13))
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
      VStack(alignment: .leading, spacing: 2) {
        Text(row.name).font(.system(size: 13, weight: .medium)).foregroundStyle(AgnesTheme.text)
        if let description = row.description {
          Text(description).font(.caption).foregroundStyle(AgnesTheme.textMuted).lineLimit(1)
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

  private func chooseUpload() {
    let panel = NSOpenPanel()
    panel.title = Vocabulary.libraryUploadFile
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    guard panel.runModal() == .OK, let url = panel.url, let executable else { return }
    Task { await model.upload(file: url, executable: executable) }
  }
}

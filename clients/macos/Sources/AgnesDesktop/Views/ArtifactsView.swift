import AgnesCore
import AppKit
import SwiftUI

struct ArtifactsView: View {
  @ObservedObject var model: ArtifactsModel
  @ObservedObject var home: ArtifactsHomeModel
  @ObservedObject var reader: ArtifactReaderModel
  @ObservedObject var comments: ReaderCommentsModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  var body: some View {
    Group {
      if reader.isOpen {
        ArtifactReaderView(
          reader: reader, comments: comments, account: account, executable: app.executableURL,
          onDetails: { id, title, watched in presentDetails(id: id, title: title, watched: watched) })
      } else {
        ArtifactsHomeView(
          home: home, reader: reader, account: account,
          onDetails: { id, title, watched in presentDetails(id: id, title: title, watched: watched) })
      }
    }
    .background(AgnesTheme.canvas)
    .sheet(
      isPresented: Binding(
        get: { model.presentedRow != nil },
        set: { isPresented in
          if !isPresented { model.dismissDetail() }
        }
      )
    ) {
      ArtifactDetailSheet(model: model, app: app, account: account)
        .frame(minWidth: 680, idealWidth: 820, minHeight: 560, idealHeight: 720)
    }
  }

  private func presentDetails(id: String, title: String, watched: Bool?) {
    guard let executable = app.executableURL else { return }
    Task {
      await model.present(
        ArtifactRow(id: id, title: title, isWatched: watched ?? false), executable: executable,
        checkingWatch: watched == nil)
    }
  }
}

struct ArtifactsHomeView: View {
  @ObservedObject var home: ArtifactsHomeModel
  @ObservedObject var reader: ArtifactReaderModel
  @ObservedObject var account: AccountModel
  let onDetails: (String, String, Bool?) -> Void

  @State private var showsAllSpaces = false
  @State private var selectedID: String?
  @State private var gridWidth: CGFloat = 900
  @FocusState private var searchFocused: Bool
  @FocusState private var gridFocused: Bool

  static let cardMinimum: CGFloat = 240
  static let cardSpacing: CGFloat = 16
  private static let hiddenPickerLabel = ""

  private var client: AgnesRESTClient? { home.client() }

  var body: some View {
    Group {
      if showsAllSpaces {
        AllSpacesView(home: home, reader: reader, account: account) { showsAllSpaces = false }
      } else {
        main
      }
    }
    .task(id: HomeLoadKey(account: account.activeAccount, resets: home.resets)) {
      showsAllSpaces = false
      await home.ensureLoaded()
    }
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
      Task { await home.ensureLoaded() }
    }
  }

  private var main: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        header
        toolbar
        if !home.query.filters.isEmpty { activeFilters }
        if home.showsShelves {
          if !home.recent.isEmpty { continueReading }
          if home.spacesEnabled, !home.spaces.isEmpty { spacesShelf }
        }
        content
      }
      .frame(maxWidth: 1320, alignment: .leading)
      .padding(28)
      .frame(maxWidth: .infinity)
    }
    .background(AgnesTheme.canvas)
    .background {
      Button(Self.hiddenPickerLabel) { searchFocused = true }
        .keyboardShortcut("f", modifiers: .command)
        .opacity(0)
        .accessibilityHidden(true)
    }
  }

  private var header: some View {
    HStack(alignment: .firstTextBaseline) {
      Text(Vocabulary.railArtifacts)
        .font(AgnesTheme.pageTitleFont)
        .foregroundStyle(AgnesTheme.text)
      if home.isRefreshing { ProgressView().controlSize(.small) }
      Spacer(minLength: 0)
      Button {
        WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.artifactsNew)
      } label: {
        HStack(spacing: 4) {
          Text(Vocabulary.artifactsNewArtifact)
          Image(systemName: "arrow.up.forward.square")
        }
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
      .help(Vocabulary.opensInYourBrowser)
    }
  }

  private var toolbar: some View {
    VStack(alignment: .leading, spacing: 12) {
      Picker(
        Self.hiddenPickerLabel,
        selection: Binding(
          get: { home.query.scope },
          set: { next in Task { await home.setScope(next) } })
      ) {
        ForEach(RemoteArtifactScope.allCases) { scope in
          Text(scope.title).tag(scope)
        }
      }
      .pickerStyle(.segmented)
      .labelsHidden()
      .frame(maxWidth: 560)
      .accessibilityLabel(Vocabulary.artifactsViewsLabel)
      HStack(spacing: AgnesTheme.compactSpacing) {
        TextField(Vocabulary.artifactsSearchPlaceholder, text: $home.searchTerm)
          .textFieldStyle(.roundedBorder)
          .frame(maxWidth: 300)
          .focused($searchFocused)
          .onChange(of: home.searchTerm) { _, _ in home.searchTermChanged() }
        filtersMenu
        Picker(
          Vocabulary.artifactsSortLabel,
          selection: Binding(
            get: { home.query.effectiveSort },
            set: { next in Task { await home.setSort(next) } })
        ) {
          ForEach(home.query.searching ? RemoteArtifactSort.allCases : RemoteArtifactSort.browsing) { sort in
            Text(sort.title).tag(sort)
          }
        }
        .pickerStyle(.menu)
        .fixedSize()
        Spacer(minLength: 0)
        Picker(Vocabulary.artifactsLayoutLabel, selection: $home.layout) {
          Image(systemName: "square.grid.2x2").tag(ArtifactsHomeLayout.grid)
            .help(Vocabulary.artifactsLayoutGrid)
          Image(systemName: "list.bullet").tag(ArtifactsHomeLayout.list)
            .help(Vocabulary.artifactsLayoutList)
        }
        .pickerStyle(.segmented)
        .labelsHidden()
        .fixedSize()
        .accessibilityLabel(Vocabulary.artifactsLayoutLabel)
      }
    }
  }

  private var filterKinds: [RemoteFilterKind] {
    RemoteFilterKind.allCases.filter { $0 != .space || home.spacesEnabled }
  }

  private var filtersMenu: some View {
    Menu {
      ForEach(filterKinds) { kind in
        Menu(kind.title) {
          Button(Vocabulary.artifactsFilterAny) { Task { await home.setFilter(kind, nil) } }
          Divider()
          ForEach(home.choices(kind)) { choice in
            Button {
              Task { await home.setFilter(kind, RemoteFilterValue(id: choice.id, title: choice.title)) }
            } label: {
              if home.query.filters[kind]?.id == choice.id {
                Label(choiceTitle(choice), systemImage: "checkmark")
              } else {
                Text(choiceTitle(choice))
              }
            }
          }
        }
      }
    } label: {
      Label(
        home.query.filters.isEmpty
          ? Vocabulary.artifactsFilters : "\(Vocabulary.artifactsFilters) (\(home.query.filters.count))",
        systemImage: "line.3.horizontal.decrease.circle")
    }
    .fixedSize()
  }

  private static func chipTitle(_ kind: String, _ value: String) -> String {
    kind + ": " + value
  }

  private func choiceTitle(_ choice: RemoteFacetChoice) -> String {
    guard let count = choice.count else { return choice.title }
    return "\(choice.title) (\(count))"
  }

  private var activeFilters: some View {
    HStack(spacing: 6) {
      ForEach(home.query.filters.chosen) { kind in
        if let value = home.query.filters[kind] {
          Button {
            Task { await home.setFilter(kind, nil) }
          } label: {
            HStack(spacing: 4) {
              Text(Self.chipTitle(kind.title, value.title))
              Image(systemName: "xmark")
            }
            .font(AgnesTheme.font(size: 12, weight: .medium))
            .foregroundStyle(AgnesTheme.selectedInk)
            .padding(.horizontal, 8)
            .padding(.vertical, 3)
            .background(AgnesTheme.actionTint, in: Capsule())
          }
          .buttonStyle(.plain)
          .accessibilityLabel(Vocabulary.artifactsRemoveFilter(kind: kind.title, value: value.title))
        }
      }
      Button(Vocabulary.artifactsClearFilters) { Task { await home.clearFilters() } }
        .buttonStyle(.link)
        .font(AgnesTheme.metaFont)
    }
  }

  private var continueReading: some View {
    VStack(alignment: .leading, spacing: 10) {
      Text(Vocabulary.artifactsContinueReading).agnesSectionLabel()
      ScrollView(.horizontal, showsIndicators: false) {
        HStack(spacing: 14) {
          ForEach(home.recent) { entry in
            RecentArtifactCard(entry: entry, client: client, onRESTError: account.handleREST) {
              reader.open(artifactID: entry.id, title: entry.title)
            }
            .frame(width: 220)
          }
        }
        .padding(.vertical, 2)
      }
    }
  }

  private var spacesShelf: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Text(Vocabulary.artifactsSpaces).agnesSectionLabel()
        Spacer(minLength: 0)
        Button(Vocabulary.artifactsAllSpaces) { showsAllSpaces = true }
          .buttonStyle(.link)
          .font(AgnesTheme.metaFont)
      }
      ScrollView(.horizontal, showsIndicators: false) {
        HStack(spacing: 14) {
          ForEach(home.spaces) { space in
            SpaceTile(row: space, client: client, onRESTError: account.handleREST) {
              reader.open(artifactID: space.id, title: space.title)
            }
            .frame(width: 220)
          }
        }
        .padding(.vertical, 2)
      }
    }
  }

  @ViewBuilder
  private var content: some View {
    switch home.phase {
    case .loading:
      ProgressView().frame(maxWidth: .infinity, minHeight: 240)
    case .failed(let failure):
      ArtifactsNotice(title: Vocabulary.artifactsLoadFailed, lede: failure.message) {
        Button(Vocabulary.retryButton) { Task { await home.reload() } }
          .buttonStyle(AgnesPrimaryButtonStyle())
      }
    case .loaded:
      if home.rows.isEmpty, !home.hasMore {
        emptyState
      } else {
        VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
          switch home.layout {
          case .grid: grid
          case .list: list
          }
          loadMore
        }
      }
    }
  }

  @ViewBuilder
  private var emptyState: some View {
    if home.query.narrowed {
      ArtifactsNotice(
        title: home.query.searching
          ? Vocabulary.artifactsNothingMatches(term: home.query.term, place: home.query.scope.title)
          : Vocabulary.artifactsNothingMatchesFilters(place: home.query.scope.title),
        lede: nil
      ) {
        Button(Vocabulary.artifactsClearFilters) { Task { await home.clearFilters() } }
          .buttonStyle(AgnesSecondaryButtonStyle())
      }
    } else {
      ArtifactsNotice(title: home.query.scope.emptyTitle, lede: nil) {
        if home.query.scope == .shared {
          Button(Vocabulary.artifactsSeeAll) { Task { await home.setScope(.all) } }
            .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
    }
  }

  private var columns: Int {
    max(1, Int((gridWidth + Self.cardSpacing) / (Self.cardMinimum + Self.cardSpacing)))
  }

  private var grid: some View {
    LazyVGrid(
      columns: [GridItem(.adaptive(minimum: Self.cardMinimum, maximum: 380), spacing: Self.cardSpacing)],
      spacing: Self.cardSpacing
    ) {
      ForEach(home.rows) { row in
        ArtifactCoverCard(
          row: row, changed: home.changedIDs.contains(row.id), selected: gridFocused && selectedID == row.id,
          client: client, onRESTError: account.handleREST
        ) {
          selectedID = row.id
          open(row)
        }
        .contextMenu { rowMenu(row) }
      }
    }
    .background {
      GeometryReader { proxy in
        Color.clear
          .onAppear { gridWidth = proxy.size.width }
          .onChange(of: proxy.size.width) { _, width in gridWidth = width }
      }
    }
    .keyboardNavigable(focused: $gridFocused, onKey: handleKey)
  }

  private var list: some View {
    LazyVStack(alignment: .leading, spacing: 4) {
      ForEach(home.rows) { row in
        ArtifactListRow(
          row: row, changed: home.changedIDs.contains(row.id), selected: gridFocused && selectedID == row.id,
          client: client, onRESTError: account.handleREST
        ) {
          selectedID = row.id
          open(row)
        }
        .contextMenu { rowMenu(row) }
      }
    }
    .keyboardNavigable(focused: $gridFocused, onKey: handleKey)
  }

  @ViewBuilder
  private var loadMore: some View {
    if home.hasMore {
      HStack(spacing: AgnesTheme.compactSpacing) {
        Button(Vocabulary.artifactsLoadMore) { Task { await home.loadMore() } }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .disabled(home.isLoadingMore || home.isRefreshing)
        if home.isLoadingMore { ProgressView().controlSize(.small) }
        Text(Vocabulary.artifactsShownOfTotal(shown: home.rows.count, total: home.total))
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
      .frame(maxWidth: .infinity)
    }
  }

  @ViewBuilder
  private func rowMenu(_ row: RemoteArtifactRow) -> some View {
    Button(Vocabulary.inboxOpen) { open(row) }
    Button(Vocabulary.readerOpenInBrowser) {
      WebLinkOpener.open(webUrl: account.webUrl, path: "/artifacts/" + AgnesRESTClient.segment(row.id))
    }
    Button(Vocabulary.readerDetails) { onDetails(row.id, row.title ?? Vocabulary.artifactsUntitled, row.isWatched) }
  }

  private func open(_ row: RemoteArtifactRow) {
    reader.open(artifactID: row.id, title: row.title)
  }

  private func handleKey(_ key: KeyEquivalent) -> KeyPress.Result {
    let ids = home.rows.map(\.id)
    guard !ids.isEmpty else { return .ignored }
    let index = selectedID.flatMap { ids.firstIndex(of: $0) }
    let step = home.layout == .grid ? columns : 1
    var next: Int
    switch key {
    case .return:
      guard let index else { return .ignored }
      open(home.rows[index])
      return .handled
    case .leftArrow: next = (index ?? 0) - 1
    case .rightArrow: next = (index ?? -1) + 1
    case .upArrow: next = (index ?? 0) - step
    case .downArrow: next = (index ?? -step) + step
    default: return .ignored
    }
    next = min(max(next, 0), ids.count - 1)
    selectedID = ids[next]
    if next >= ids.count - step, home.hasMore { Task { await home.loadMore() } }
    return .handled
  }
}

extension View {
  fileprivate func keyboardNavigable(
    focused: FocusState<Bool>.Binding, onKey: @escaping (KeyEquivalent) -> KeyPress.Result
  ) -> some View {
    focusable()
      .focused(focused)
      .focusEffectDisabled()
      .onKeyPress(keys: [.leftArrow, .rightArrow, .upArrow, .downArrow, .return]) { press in
        onKey(press.key)
      }
  }
}

struct ArtifactsNotice<Actions: View>: View {
  let title: String
  let lede: String?
  @ViewBuilder let actions: () -> Actions

  var body: some View {
    VStack(spacing: 10) {
      Text(title)
        .font(AgnesTheme.font(size: 16, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
        .multilineTextAlignment(.center)
        .frame(maxWidth: 520)
      if let lede {
        Text(lede)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.textSecondary)
          .multilineTextAlignment(.center)
          .frame(maxWidth: 460)
      }
      actions()
    }
    .frame(maxWidth: .infinity, minHeight: 280)
  }
}

struct ArtifactCoverCard: View {
  let row: RemoteArtifactRow
  let changed: Bool
  let selected: Bool
  let client: AgnesRESTClient?
  let onRESTError: (Error, String) -> Void
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      VStack(alignment: .leading, spacing: 0) {
        CoverImageView(path: row.coverURL, client: client, isSpace: row.isSpace, onRESTError: onRESTError)
          .frame(height: 150)
          .frame(maxWidth: .infinity)
        VStack(alignment: .leading, spacing: 6) {
          HStack(alignment: .top, spacing: 6) {
            if changed { UpdatedDot() }
            Text(row.title ?? Vocabulary.artifactsUntitled)
              .font(AgnesTheme.font(size: 14, weight: .semibold))
              .foregroundStyle(AgnesTheme.text)
              .lineLimit(2)
              .multilineTextAlignment(.leading)
          }
          ArtifactRowMeta(row: row)
        }
        .padding(12)
      }
      .frame(maxWidth: .infinity, alignment: .topLeading)
      .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .clipShape(RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .overlay {
        RoundedRectangle(cornerRadius: AgnesTheme.cardRadius)
          .stroke(selected ? AgnesTheme.action : AgnesTheme.border, lineWidth: selected ? 2 : 1)
      }
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

struct ArtifactListRow: View {
  let row: RemoteArtifactRow
  let changed: Bool
  let selected: Bool
  let client: AgnesRESTClient?
  let onRESTError: (Error, String) -> Void
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      HStack(spacing: 12) {
        CoverImageView(path: row.coverURL, client: client, isSpace: row.isSpace, onRESTError: onRESTError)
          .frame(width: 72, height: 46)
          .clipShape(RoundedRectangle(cornerRadius: 6))
        VStack(alignment: .leading, spacing: 3) {
          HStack(spacing: 6) {
            if changed { UpdatedDot() }
            Text(row.title ?? Vocabulary.artifactsUntitled)
              .font(AgnesTheme.font(size: 13, weight: .semibold))
              .foregroundStyle(AgnesTheme.text)
              .lineLimit(1)
          }
          ArtifactRowMeta(row: row)
        }
        Spacer(minLength: 0)
      }
      .padding(.horizontal, 10)
      .padding(.vertical, 6)
      .agnesRowHighlight(isSelected: selected)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

struct ArtifactRowMeta: View {
  let row: RemoteArtifactRow

  var body: some View {
    HStack(spacing: 8) {
      if row.isSpace {
        Label(Vocabulary.artifactsFilterSpace, systemImage: "square.grid.2x2")
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
      if row.isFinal { ArtifactStatusPill(status: "final") }
      if let owner = row.ownerName {
        Text(owner)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textSecondary)
          .lineLimit(1)
      }
      Spacer(minLength: 0)
      if let comments = row.openComments, comments > 0 {
        HStack(spacing: 3) {
          Image(systemName: "text.bubble")
          Text(String(comments))
        }
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .help(Vocabulary.artifactsOpenComments(count: comments))
      }
      if let updated = row.updatedAt { TimestampText(iso: updated) }
    }
  }
}

struct UpdatedDot: View {
  var body: some View {
    Circle()
      .fill(AgnesTheme.action)
      .frame(width: 8, height: 8)
      .padding(.top, 5)
      .help(Vocabulary.artifactsUpdatedSinceOpened)
      .accessibilityLabel(Vocabulary.artifactsUpdatedSinceOpened)
  }
}

struct RecentArtifactCard: View {
  let entry: RemoteRecentEntry
  let client: AgnesRESTClient?
  let onRESTError: (Error, String) -> Void
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      VStack(alignment: .leading, spacing: 0) {
        CoverImageView(path: entry.coverURL, client: client, onRESTError: onRESTError)
          .frame(height: 110)
          .frame(maxWidth: .infinity)
        VStack(alignment: .leading, spacing: 4) {
          HStack(alignment: .top, spacing: 6) {
            if entry.changed { UpdatedDot() }
            Text(entry.title ?? Vocabulary.artifactsUntitled)
              .font(AgnesTheme.font(size: 13, weight: .semibold))
              .foregroundStyle(AgnesTheme.text)
              .lineLimit(2)
              .multilineTextAlignment(.leading)
          }
          HStack(spacing: 6) {
            if let owner = entry.ownerName {
              Text(owner)
                .font(AgnesTheme.metaFont)
                .foregroundStyle(AgnesTheme.textSecondary)
                .lineLimit(1)
            }
            Spacer(minLength: 0)
            TimestampText(iso: entry.openedAt)
          }
        }
        .padding(10)
      }
      .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .clipShape(RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .overlay {
        RoundedRectangle(cornerRadius: AgnesTheme.cardRadius).stroke(AgnesTheme.border, lineWidth: 1)
      }
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

struct SpaceTile: View {
  let row: RemoteArtifactRow
  let client: AgnesRESTClient?
  let onRESTError: (Error, String) -> Void
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      VStack(alignment: .leading, spacing: 0) {
        CoverImageView(path: row.coverURL, client: client, isSpace: true, onRESTError: onRESTError)
          .frame(height: 100)
          .frame(maxWidth: .infinity)
        VStack(alignment: .leading, spacing: 4) {
          Text(row.title ?? Vocabulary.artifactsUntitled)
            .font(AgnesTheme.font(size: 13, weight: .semibold))
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(2)
            .multilineTextAlignment(.leading)
          if let count = row.spaceMemberCount {
            Text(Vocabulary.artifactsSpaceCount(count: count))
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.textMuted)
          }
        }
        .padding(10)
      }
      .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .clipShape(RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .overlay {
        RoundedRectangle(cornerRadius: AgnesTheme.cardRadius).stroke(AgnesTheme.border, lineWidth: 1)
      }
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

struct AllSpacesView: View {
  @ObservedObject var home: ArtifactsHomeModel
  @ObservedObject var reader: ArtifactReaderModel
  @ObservedObject var account: AccountModel
  let onBack: () -> Void

  @State private var term = ""

  private var shown: [RemoteArtifactRow] {
    let trimmed = term.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return home.allSpaces }
    return home.allSpaces.filter { ($0.title ?? "").localizedStandardContains(trimmed) }
  }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
        HStack(spacing: 10) {
          Button(action: onBack) { Image(systemName: "chevron.left") }
            .buttonStyle(.borderless)
            .keyboardShortcut("[", modifiers: .command)
            .accessibilityLabel(Vocabulary.readerBack)
          Text(Vocabulary.artifactsAllSpaces)
            .font(AgnesTheme.pageTitleFont)
            .foregroundStyle(AgnesTheme.text)
          Spacer(minLength: 0)
        }
        TextField(Vocabulary.artifactsSearchSpaces, text: $term)
          .textFieldStyle(.roundedBorder)
          .frame(maxWidth: 320)
        switch home.allSpacesPhase {
        case .loading:
          ProgressView().frame(maxWidth: .infinity, minHeight: 200)
        case .failed(let failure):
          ArtifactsNotice(title: Vocabulary.artifactsLoadFailed, lede: failure.message) {
            Button(Vocabulary.retryButton) { Task { await home.loadAllSpaces() } }
              .buttonStyle(AgnesPrimaryButtonStyle())
          }
        case .loaded:
          if shown.isEmpty {
            ArtifactsNotice(
              title: home.allSpaces.isEmpty ? Vocabulary.artifactsSpacesEmpty : Vocabulary.artifactsNoSpaceMatches,
              lede: nil
            ) { EmptyView() }
          } else {
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 220, maximum: 320), spacing: 14)], spacing: 14) {
              ForEach(shown) { space in
                SpaceTile(row: space, client: home.client(), onRESTError: account.handleREST) {
                  reader.open(artifactID: space.id, title: space.title)
                }
              }
            }
          }
        }
      }
      .frame(maxWidth: 1320, alignment: .leading)
      .padding(28)
      .frame(maxWidth: .infinity)
    }
    .task { await home.loadAllSpaces() }
  }
}

extension RemoteArtifactScope {
  var title: String {
    switch self {
    case .all: Vocabulary.artifactsViewAll
    case .mine: Vocabulary.artifactsViewMine
    case .shared: Vocabulary.artifactsViewShared
    case .watching: Vocabulary.artifactsViewWatching
    }
  }

  var emptyTitle: String {
    switch self {
    case .all: Vocabulary.artifactsEmptyAll
    case .mine: Vocabulary.artifactsEmptyMine
    case .shared: Vocabulary.artifactsEmptyShared
    case .watching: Vocabulary.artifactsEmptyWatching
    }
  }
}

extension RemoteArtifactSort {
  var title: String {
    switch self {
    case .relevance: Vocabulary.artifactsSortRelevance
    case .updated: Vocabulary.artifactsSortUpdated
    case .created: Vocabulary.artifactsSortCreated
    case .title: Vocabulary.artifactsSortTitle
    }
  }
}

extension RemoteFilterKind {
  var title: String {
    switch self {
    case .space: Vocabulary.artifactsFilterSpace
    case .owner: Vocabulary.artifactsFilterOwner
    case .status: Vocabulary.artifactsStatusLabel
    case .label: Vocabulary.artifactsFilterLabel
    case .tag: Vocabulary.artifactsFilterTag
    case .data: Vocabulary.artifactsFilterData
    }
  }
}

extension RemoteFailure {
  var message: String {
    switch self {
    case .signIn: Vocabulary.readerFailed
    case .noAccess: Vocabulary.readerNoAccess
    case .updating: Vocabulary.readerUpdating
    case .restarting: Vocabulary.readerRestarting
    case .offline: Vocabulary.readerOffline
    case .other: Vocabulary.artifactsLoadFailed
    }
  }
}

struct ArtifactStatusPill: View {
  let status: String

  var body: some View {
    let isFinal = status == "final"
    Text(isFinal ? Vocabulary.artifactsStatusFinal : Vocabulary.artifactsStatusDraft)
      .font(AgnesTheme.font(size: 11, weight: .semibold))
      .foregroundStyle(isFinal ? AgnesTheme.successInk : AgnesTheme.textSecondary)
      .padding(.horizontal, 7)
      .padding(.vertical, 2)
      .background(
        isFinal ? AgnesTheme.successBackground : AgnesTheme.surfaceSunken, in: Capsule())
  }
}

struct ArtifactAccessLabel: View {
  let access: ArtifactAccess

  var body: some View {
    HStack(spacing: 3) {
      Image(systemName: access.systemImage)
      Text(access.title)
    }
    .font(AgnesTheme.metaFont)
    .foregroundStyle(AgnesTheme.textMuted)
    .lineLimit(1)
  }
}

struct ArtifactChips: View {
  let values: [String]

  var body: some View {
    if !values.isEmpty {
      HStack(spacing: 4) {
        ForEach(Array(values.prefix(4).enumerated()), id: \.offset) { _, value in
          Text(value)
            .font(AgnesTheme.font(size: 11, weight: .medium))
            .foregroundStyle(AgnesTheme.selectedInk)
            .lineLimit(1)
            .padding(.horizontal, 6)
            .padding(.vertical, 1)
            .background(AgnesTheme.actionTint, in: Capsule())
        }
      }
    }
  }
}

private struct HomeLoadKey: Equatable {
  let account: AgnesAccount?
  let resets: Int
}

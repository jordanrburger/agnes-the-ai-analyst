import AgnesCore
import SwiftUI
import UIKit

struct ArtifactRoute: Hashable, Sendable {
  let id: String
  let title: String
  var pageID: String?
  var fragment: String?
  var version: Int?
  var spaceIndex = false
  var comment: CommentLink?
  var waiting: WaitingComment?
  var openedFrom: URL?

  func openedLink(pageID: String?, version: Int?) -> URL? {
    pageID == self.pageID && version == self.version ? openedFrom : nil
  }
}

enum LandingStep: Equatable {
  case stay
  case show
  case comments
  case reload

  static func of(_ target: ArtifactRoute, pageID: String?, hasComments: Bool) -> LandingStep {
    if target.pageID != pageID || target.fragment != nil { return .show }
    guard target.comment != nil else { return .stay }
    return hasComments ? .comments : .reload
  }
}

struct ArtifactListView: View {
  @Environment(AppModel.self) private var app
  @Environment(\.horizontalSizeClass) private var sizeClass
  let session: AuthSession
  let loader: CoverLoader?
  @State private var model = ArtifactListModel()
  @State private var home = ArtifactHomeModel()
  @State private var browse = BrowsePath()
  @State private var indexes = SpaceIndexCache()
  @State private var view: ArtifactView
  @State private var sort: ArtifactSort = .updated
  @State private var searchSort: ArtifactSort = .relevance
  @State private var filters = ArtifactFilters()
  @State private var draft = ArtifactFilters()
  @State private var filtering = false
  @State private var searchesAll = false
  @State private var query = ""
  @State private var spaceName = ""
  @State private var removing: String?
  @State private var waiting: [String: Int] = [:]
  @State private var confirmingSignOut = false
  @State private var signingOut = false

  init(session: AuthSession, loader: CoverLoader?) {
    self.session = session
    self.loader = loader
    _view = State(initialValue: ArtifactViewStore(defaults: .standard).load(session))
  }

  var body: some View {
    ListDetailView(
      path: Binding(get: { browse.path }, set: { browse.setPath($0) }), firstRow: firstRow,
      emptyText: PhoneText.pickArtifact, emptySymbol: "doc.text", browse: column
    ) {
      library
    } detail: { route in
      if let api = app.api, let reader = route.reader {
        ArtifactScreen(route: reader, api: api)
      }
    }
    .environment(\.pushArtifact) { route in browse.setPath(browse.path + [.artifact(route)]) }
    .environment(\.spaceBeside, browse.spaceBeside)
    .environment(\.spaceListBeside, listsSpaceBeside)
    .environment(\.spaceIndexes, indexes)
    .tint(Paper.action)
    .sheet(isPresented: $filtering) {
      let api = app.api
      ArtifactFilterSheet(
        filters: $draft, query: shownQuery, backend: api, counts: effectiveView != .shared && !searching,
        onUnauthorized: { if let api { app.expire(rejecting: api) } }
      ) {
        filters = draft
        searchesAll = false
        filtering = false
      }
    }
    .offlineRemoval($removing, origin: session.origin)
    .signOutConfirmation(isPresented: $confirmingSignOut, signingOut: $signingOut)
    .onChange(of: sizeClass, initial: true) { _, size in
      var still = Transaction()
      still.disablesAnimations = true
      withTransaction(still) { browse.fold(wide: size == .regular) }
    }
    .onChange(of: browse) { _, next in
      indexes.keep(Set((next.path + next.list).compactMap { $0.reader?.id }))
    }
  }

  private var library: some View {
    List {
      if offline { offlineNotice }
      if searching {
        searchResults
      } else {
        continueSection
        spacesSection
        listSection
      }
    }
    .listStyle(.insetGrouped)
    .listSectionSpacing(.compact)
    .scrollContentBackground(.hidden)
    .background(Paper.canvas)
    .navigationTitle(PhoneText.artifactsTitle)
    .searchable(
      text: $query, placement: sizeClass == .regular ? .automatic : .navigationBarDrawer(displayMode: .always),
      prompt: offline || effectiveView == .phone ? PhoneText.searchOnPhone : PhoneText.searchArtifacts
    )
    .serverBanner(shown: !offline && (model.phase == .loaded || effectiveView == .phone))
    .refreshable { await refresh() }
    .onServerReturn(visible: app.tab == .artifacts) { Task { await refresh() } }
    .onAppear(perform: readWaiting)
    .onChange(of: browse.hasReader) { _, reading in
      readWaiting()
      if !reading, let api = app.api { Task { await home.loadRecent(api: api, onUnauthorized: expire(api)) } }
    }
    .onChange(of: view) { _, _ in readWaiting() }
    .onChange(of: home.recentAnswer) { _, answer in
      if let answer { app.openings.reconcile(session.origin, with: answer) }
    }
    .onChange(of: app.commentDrafts.turn) { _, _ in readWaiting() }
    .onChange(of: query) { _, query in
      if query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { searchesAll = false }
    }
    .task(id: shownQuery) {
      guard !offline, effectiveView != .phone, !model.shows(shownQuery) else { return }
      if searching {
        try? await Task.sleep(for: .milliseconds(300))
        guard !Task.isCancelled else { return }
      }
      await reloadList()
    }
    .task(id: app.sceneActive) {
      guard app.sceneActive, let api = app.api, home.isStale() else { return }
      await home.refresh(api: api, onUnauthorized: expire(api))
    }
    .onChange(of: app.offline.network.reachable) { _, reachable in
      if reachable { Task { await refresh() } }
    }
    .task(id: RecoveryKey(waiting: model.unreachable && !away, active: app.sceneActive)) { await waitForServer() }
    .toolbar {
      AccountToolbar(session: session, confirmingSignOut: $confirmingSignOut, signingOut: signingOut)
    }
    .floatingAgnes()
  }

  private var column: ListColumn {
    ListColumn(
      path: Binding(get: { browse.list }, set: { browse.setList($0) }),
      screen: { AnyView(listScreen($0)) },
      placeholder: continued.first.map { entry in
        AnyView(
          ContinuePreview(entry: entry, loader: loader, copy: app.offline.copy(entry.id, origin: session.origin)) {
            openContinued(entry)
          })
      })
  }

  @ViewBuilder
  private func listScreen(_ route: ScreenRoute) -> some View {
    switch route {
    case .recent:
      RecentScreen(
        entries: recentEntries, model: home, offline: offline,
        onMore: { if let api = app.api { await home.loadMoreRecent(api: api, onUnauthorized: expire(api)) } },
        onRefresh: { if let api = app.api { await home.loadRecent(api: api, onUnauthorized: expire(api)) } },
        row: { AnyView(continueRow($0, key: "recent")) })
    case .spaces:
      SpacesScreen(
        spaces: shownSpaces, name: $spaceName, model: home, offline: offline,
        onRefresh: { if let api = app.api { await home.loadSpaces(api: api, onUnauthorized: expire(api)) } },
        row: { AnyView(artifactRow($0)) })
    case .space(let space):
      spaceList(space)
    case .artifact, .agent:
      EmptyView()
    }
  }

  @ViewBuilder
  private func spaceList(_ space: ArtifactRoute) -> some View {
    let copy = offline ? app.offline.copy(space.id, origin: session.origin) : nil
    Group {
      if let copy, copy.access != .open {
        ListMessage(title: nil, message: OfflineText.locked(copy.access), actionTitle: PhoneText.tryAgain) {
          Task { await refresh() }
        }
        .frame(maxHeight: .infinity)
        .background(Paper.canvas)
      } else if let api = app.api {
        SpaceIndexScreen(spaceID: space.id, api: api, stored: copy?.openIndex)
      }
    }
    .environment(\.opensBeside) { browse.open($0) }
    .environment(\.shownArtifacts, Set(browse.path.compactMap { $0.reader?.id }))
    .navigationTitle(space.title)
    .navigationBarTitleDisplayMode(.inline)
  }

  private var listsSpaceBeside: Bool {
    guard let id = browse.spaceBeside else { return false }
    guard offline else { return indexes.model(id).phase == .loaded }
    return app.offline.copy(id, origin: session.origin)?.openIndex != nil
  }

  private var firstRow: String? {
    if searching { return nil }
    return continued.first.map { "continue:" + $0.id } ?? model.rows.first?.id
  }

  private var term: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

  private var searching: Bool { !term.isEmpty }

  private var offline: Bool {
    ArtifactHomeModel.isOffline(
      app.offline.network, unreachable: model.unreachable, away: away, loaded: model.phase == .loaded,
      saved: !app.offline.copies(origin: session.origin).isEmpty)
  }

  private var away: Bool { app.servers.isAway(session.origin) }

  private var listsSaved: Bool { app.offline.listsSaved(session.origin) }

  private var effectiveView: ArtifactView {
    if searchesAll { return .all }
    return view == .phone && !listsSaved ? .all : view
  }

  private var shownQuery: ArtifactQuery {
    ArtifactQuery(
      view: effectiveView, term: term, sort: searching ? searchSort : sort,
      filters: searchesAll ? ArtifactFilters() : filters)
  }

  private var views: [ArtifactView] { ArtifactView.allCases.filter { $0 != .phone || listsSaved } }

  private var opened: [RecentEntry] {
    let asked = offline ? nil : home.recentAsked
    let copies = app.offline.copies(origin: session.origin).compactMap { copy -> RecentEntry? in
      guard let date = app.offline.openedAt(copy.manifest.artifactID, origin: session.origin),
        asked.map({ date > $0 }) ?? true
      else { return nil }
      return RecentEntry(
        id: copy.manifest.artifactID, title: copy.manifest.facts.title, openedAt: date,
        isSpace: copy.manifest.index != nil)
    }
    let spaces = Set(home.spaces.map(\.id))
    return ContinueList.merge(
      server: home.recent, local: app.openings.list(session.origin, asOf: asked) + copies, closed: home.closed
    ).map { entry in
      guard spaces.contains(entry.id) else { return entry }
      var space = entry
      space.isSpace = true
      return space
    }
  }

  private var recentEntries: [RecentEntry] {
    offline ? opened.filter { app.offline.copy($0.id, origin: session.origin) != nil } : opened
  }

  private var continued: [RecentEntry] { Array(recentEntries.prefix(ContinueList.shown)) }

  private var shownSpaces: [ArtifactSummary] {
    let saved = app.offline.copies(origin: session.origin).filter { $0.manifest.index != nil }
    var spaces = home.spaces
    if offline {
      spaces = spaces.filter { app.offline.copy($0.id, origin: session.origin) != nil }
      let known = Set(spaces.map(\.id))
      spaces += saved.filter { !known.contains($0.manifest.artifactID) }.map(ArtifactSummary.saved)
    }
    let dates = Dictionary(opened.map { ($0.id, $0.openedAt) }, uniquingKeysWith: { first, _ in first })
    return SpaceOrder.sorted(spaces, opened: dates)
  }

  private var phoneCopies: [OfflineCopy] {
    app.offline.copies(origin: session.origin).filter {
      term.isEmpty || $0.manifest.facts.title.localizedCaseInsensitiveContains(term)
    }
  }

  private func expire(_ api: AgnesAPI) -> @MainActor () -> Void { app.rejection(of: api) }

  private func readWaiting() {
    let drafts = app.api.flatMap { app.commentDrafts(for: $0) }?.waiting ?? []
    waiting = drafts.reduce(into: [:]) { $0[$1.place.artifactID, default: 0] += 1 }
  }

  private func reloadList() async {
    guard let api = app.api, effectiveView != .phone else { return }
    await model.reload(api: api, query: shownQuery, onUnauthorized: expire(api))
  }

  private func refresh() async {
    guard let api = app.api else { return }
    app.offline.clearRefusals(session.origin)
    async let sections: Void = home.refresh(api: api, onUnauthorized: expire(api))
    if effectiveView == .phone {
      await app.offline.verifyDue()
      if model.unreachable { await model.reload(api: api, query: ArtifactQuery(), onUnauthorized: expire(api)) }
    } else {
      await reloadList()
    }
    await sections
  }

  private func waitForServer() async {
    guard app.sceneActive, model.unreachable, !away else { return }
    while !Task.isCancelled, let api = app.api {
      try? await Task.sleep(for: .seconds(30))
      guard !Task.isCancelled else { return }
      do {
        _ = try await api.artifacts(ArtifactQuery(), offset: 0, limit: 1)
        guard !Task.isCancelled else { return }
        Task { await refresh() }
        return
      } catch APIError.unauthorized {
        expire(api)()
        return
      } catch {
        continue
      }
    }
  }

  private func choose(_ next: ArtifactView) {
    searchesAll = false
    view = next
    ArtifactViewStore(defaults: .standard).save(next, for: session)
  }

  private var offlineNotice: some View {
    let outage = app.offline.network.reachable ? app.servers.outage(session.origin) : nil
    return ListNote(
      text: outage.map(ServerText.savedNotice)
        ?? (app.offline.copies(origin: session.origin).isEmpty ? OfflineText.noConnection : OfflineText.offlineList),
      actionTitle: outage?.slow == true ? PhoneText.tryAgain : nil
    ) { app.servers.tryAgain(session.origin) }
  }

  @ViewBuilder
  private var continueSection: some View {
    let entries = continued
    let failed = home.recentFailure != nil && !offline && !away
    if !entries.isEmpty {
      Section {
        ForEach(entries) { continueRow($0, key: "continue", brief: sizeClass != .regular).id("continue:" + $0.id) }
        if failed { recentNote(PhoneText.refreshFailed) }
      } header: {
        HomeHeader(title: PhoneText.continueTitle, action: PhoneText.seeAll, label: PhoneText.recentTitle) {
          browse.open(.recent)
        }
      } footer: {
        asOf(home.recentAt, failed: failed)
      }
    } else if failed || (home.recentLoading && home.recentAt == nil && !offline) {
      Section {
        if failed { recentNote(PhoneText.loadFailed) } else { SkeletonRow().listRowBackground(Paper.surface) }
      } header: {
        Text(PhoneText.continueTitle).font(.headline).foregroundStyle(Paper.text).textCase(nil)
      }
    }
  }

  private func recentNote(_ text: String) -> some View {
    ListNote(text: text, actionTitle: PhoneText.tryAgain) {
      if let api = app.api { Task { await home.loadRecent(api: api, onUnauthorized: expire(api)) } }
    }
  }

  @ViewBuilder
  private var spacesSection: some View {
    let spaces = shownSpaces
    if !spaces.isEmpty {
      Section {
        SpaceTiles(
          spaces: Array(spaces.prefix(sizeClass == .regular ? SpaceOrder.tiles : SpaceOrder.compactTiles)),
          low: sizeClass != .regular, origin: session.origin, removing: $removing,
          shown: { browse.shows($0) }
        ) { browse.open($0.route) }
        .id("spaces")
        .keepsListPlace("spaces")
        .listRowBackground(Color.clear)
        .listRowInsets(EdgeInsets())
      } header: {
        HomeHeader(
          title: PhoneText.spacesTitle, action: allSpaces(spaces.count),
          label: "\(allSpaces(spaces.count)) \(PhoneText.spacesTitle)"
        ) {
          browse.open(.spaces)
        }
      } footer: {
        asOf(home.spacesAt, failed: home.spacesFailure != nil)
      }
    } else if home.spacesLoading, home.spacesAt == nil, home.spacesFailure == nil, !offline {
      Section {
        SkeletonRow().listRowBackground(Paper.surface)
      } header: {
        Text(PhoneText.spacesTitle).foregroundStyle(Paper.textMuted).textCase(nil)
      }
    } else if home.spacesAt == nil, home.spacesFailure != nil, !offline, !away, !model.unreachable {
      Section {
        ListNote(text: PhoneText.loadFailed, actionTitle: PhoneText.tryAgain) {
          if let api = app.api { Task { await home.loadSpaces(api: api, onUnauthorized: expire(api)) } }
        }
      } header: {
        Text(PhoneText.spacesTitle).foregroundStyle(Paper.textMuted).textCase(nil)
      }
    }
  }

  private func allSpaces(_ count: Int) -> String {
    home.spacesComplete && !offline ? PhoneText.allCount(count) : PhoneText.seeAll
  }

  @ViewBuilder
  private func asOf(_ date: Date?, failed: Bool) -> some View {
    if offline || failed, let date {
      Text(PhoneText.asOf(OfflineText.stamp(date))).foregroundStyle(Paper.textMuted)
    }
  }

  private var listHeader: some View {
    ArtifactListHeader(
      view: Binding(get: { offline ? .phone : effectiveView }, set: { choose($0) }), views: views,
      locked: offline, server: !offline && effectiveView != .phone,
      sort: searching ? $searchSort : $sort, sorts: searching ? ArtifactSort.allCases : ArtifactSort.browsing,
      filters: searchesAll ? ArtifactFilters() : filters, removeFilter: { filters[$0] = nil }
    ) {
      draft = filters
      filtering = true
    }
  }

  @ViewBuilder
  private var listSection: some View {
    if offline || effectiveView == .phone {
      Section {
        if phoneCopies.isEmpty {
          ListMessage(
            title: OfflineText.emptyTitle, message: OfflineText.emptyBody,
            actionTitle: offline ? PhoneText.tryAgain : nil
          ) { Task { await refresh() } }
          .listRowBackground(Color.clear)
        }
        phoneRows(.manual)
      } header: {
        listHeader
      }
      if phoneCopies.contains(where: { $0.manifest.kind == .automatic }) {
        Section {
          phoneRows(.automatic)
        } header: {
          Text(OfflineText.recentlyRead).foregroundStyle(Paper.textMuted).textCase(nil)
        }
      }
    } else {
      Section {
        serverRows(excluding: [])
      } header: {
        listHeader
      }
    }
  }

  @ViewBuilder
  private var searchResults: some View {
    let phone = offline || effectiveView == .phone
    let local = phone ? phoneCopies : shownQuery.showsPhoneFirst ? Array(phoneCopies.prefix(3)) : []
    if phone {
      Section {
        if local.isEmpty {
          ListMessage(title: nil, message: OfflineText.noMatches, actionTitle: emptyAction) { emptyPerformed() }
            .listRowBackground(Color.clear)
        }
        ForEach(local, id: \.manifest.artifactID) { phoneRow($0) }
      } header: {
        listHeader
      }
    } else {
      if !local.isEmpty {
        Section {
          ForEach(local, id: \.manifest.artifactID) { localMatch($0) }
        } header: {
          Text(OfflineText.scope).foregroundStyle(Paper.textMuted).textCase(nil)
        }
      }
      Section {
        serverRows(excluding: Set(local.map(\.manifest.artifactID)))
      } header: {
        listHeader
      }
    }
  }

  private var emptyAction: String {
    offline || !(view == .phone) ? PhoneText.clearSearch : PhoneText.searchAllArtifacts
  }

  private func emptyPerformed() {
    if offline || view != .phone { query = "" } else { searchesAll = true }
  }

  @ViewBuilder
  private func localMatch(_ copy: OfflineCopy) -> some View {
    if let row = model.rows.first(where: { $0.id == copy.manifest.artifactID }), model.query.term == term {
      artifactRow(row)
    } else {
      phoneRow(copy)
    }
  }

  @ViewBuilder
  private func phoneRows(_ kind: OfflineKind) -> some View {
    ForEach(phoneCopies.filter { $0.manifest.kind == kind }, id: \.manifest.artifactID) { phoneRow($0) }
  }

  private func phoneRow(_ copy: OfflineCopy) -> some View {
    let id = copy.manifest.artifactID
    let route = copy.route
    return ListDetailRow(route: route, selected: browse.shows(id)) {
      browse.open(route)
    } label: {
      OfflineRow(
        copy: copy, activity: app.offline.activity(id, origin: session.origin),
        kept: app.offline.kept(id, origin: session.origin), waiting: waiting[id] ?? 0,
        space: app.offline.spaceSave(id, origin: session.origin)
      )
      .offlineSwipe(id, origin: session.origin)
      .keepsListPlace(id)
    }
    .offlineRowActions(id, origin: session.origin, removing: $removing, confirms: false)
  }

  private func route(_ entry: RecentEntry) -> ScreenRoute {
    offline ? app.offline.copy(entry.id, origin: session.origin)?.route ?? entry.route : entry.route
  }

  private func openContinued(_ entry: RecentEntry) {
    if !offline, let link = entry.publicLink {
      HandOffs.shared.open(link)
    } else {
      browse.open(route(entry))
    }
  }

  @ViewBuilder
  private func continueRow(_ entry: RecentEntry, key: String, brief: Bool = false) -> some View {
    if !offline, let link = entry.publicLink {
      Button {
        HandOffs.shared.open(link)
      } label: {
        RecentRowView(entry: entry, loader: loader, brief: brief, copy: nil, activity: nil, space: nil)
          .contentShape(Rectangle())
          .keepsListPlace(key + ":" + entry.id)
      }
      .tint(Paper.text)
      .listRowBackground(Paper.surface)
      .accessibilityAddTraits(.isLink)
      .accessibilityHint(PhoneText.appOpensInSafari)
    } else {
      continuedRow(entry, key: key, brief: brief)
    }
  }

  private func continuedRow(_ entry: RecentEntry, key: String, brief: Bool) -> some View {
    let route = route(entry)
    return ListDetailRow(route: route, selected: browse.shows(entry.id)) {
      browse.open(route)
    } label: {
      RecentRowView(
        entry: entry, loader: loader, brief: brief, copy: app.offline.copy(entry.id, origin: session.origin),
        activity: app.offline.activity(entry.id, origin: session.origin),
        space: app.offline.spaceSave(entry.id, origin: session.origin)
      )
      .offlineSwipe(entry.id, origin: session.origin)
      .keepsListPlace(key + ":" + entry.id)
    }
    .offlineRowActions(entry.id, origin: session.origin, removing: $removing, confirms: false)
  }

  private func artifactRow(_ row: ArtifactSummary) -> some View {
    let route = row.route
    return ListDetailRow(route: route, selected: browse.shows(row.id)) {
      browse.open(route)
    } label: {
      ArtifactRowView(
        row: row, loader: loader, searching: searching,
        copy: app.offline.copy(row.id, origin: session.origin),
        activity: app.offline.activity(row.id, origin: session.origin),
        space: app.offline.spaceSave(row.id, origin: session.origin)
      )
      .offlineSwipe(row.id, origin: session.origin)
      .keepsListPlace(row.id)
    }
    .offlineRowActions(row.id, origin: session.origin, removing: $removing, confirms: false)
  }

  @ViewBuilder
  private func serverRows(excluding local: Set<String>) -> some View {
    switch model.phase {
    case .loading:
      ForEach(0..<6, id: \.self) { _ in
        SkeletonRow().listRowBackground(Paper.surface)
      }
    case .failed(let message):
      LoadFailure(message: message) { Task { await refresh() } }
      .listRowBackground(Color.clear)
    case .loaded:
      if let failure = model.refreshFailure, !away {
        ListNote(text: "\(PhoneText.refreshFailed) \(failure)", actionTitle: PhoneText.tryAgain) {
          Task { await reloadList() }
        }
      }
      if model.refreshing {
        SearchProgressRow().listRowBackground(Color.clear)
      }
      if searching, model.query.searching, model.degraded || model.partial {
        ListNote(text: model.degraded ? PhoneText.wordsOnly : PhoneText.searchPartial)
      }
      let rows = model.rows.filter { !local.contains($0.id) }
      if model.rows.isEmpty, !model.hasMore, !model.refreshing, local.isEmpty {
        emptyList
      }
      ForEach(rows) { row in
        artifactRow(row).opacity(model.refreshing ? 0.5 : 1)
      }
      if let failure = model.moreFailure, !away {
        ListNote(text: "\(PhoneText.moreFailed) \(failure)", actionTitle: PhoneText.tryAgain) {
          Task { await loadMore() }
        }
      } else if model.hasMore, !model.refreshing, !away {
        SkeletonRow()
          .listRowBackground(Paper.surface)
          .task(id: model.place) { await loadMore() }
      }
    }
  }

  @ViewBuilder
  private var emptyList: some View {
    if shownQuery.narrowed, searching {
      ListMessage(title: nil, message: PhoneText.noArtifactMatches, actionTitle: PhoneText.searchAllArtifacts) {
        searchesAll = true
      }
      .listRowBackground(Color.clear)
    } else if searching {
      ListMessage(title: nil, message: PhoneText.noArtifactMatches, actionTitle: PhoneText.clearSearch) { query = "" }
        .listRowBackground(Color.clear)
    } else if !filters.isEmpty {
      ListMessage(title: nil, message: PhoneText.noFilterMatches, actionTitle: PhoneText.clearFilters) {
        filters = ArtifactFilters()
      }
      .listRowBackground(Color.clear)
    } else if effectiveView != .all {
      ListMessage(title: nil, message: PhoneText.viewEmpty).listRowBackground(Color.clear)
    } else {
      ListMessage(title: PhoneText.artifactsEmptyTitle, message: PhoneText.artifactsEmptyBody)
        .listRowBackground(Color.clear)
    }
  }

  private func loadMore() async {
    guard let api = app.api else { return }
    await model.loadMore(api: api, onUnauthorized: expire(api))
  }
}

private struct RecoveryKey: Equatable {
  let waiting: Bool
  let active: Bool
}

extension OfflineCopy {
  var openIndex: OfflineSpaceIndex? { access == .open ? manifest.index : nil }

  var route: ScreenRoute {
    let route = ArtifactRoute(id: manifest.artifactID, title: manifest.facts.title, pageID: manifest.landing)
    return manifest.index != nil && route.pageID == nil ? .space(route) : .artifact(route)
  }
}

extension ArtifactSummary {
  static func saved(_ copy: OfflineCopy) -> ArtifactSummary {
    ArtifactSummary(
      id: copy.manifest.artifactID, title: copy.manifest.facts.title, ownerName: nil, updatedAt: nil, coverURL: nil,
      isSpace: true, snippet: nil, section: nil, memberCount: copy.openIndex?.items.count)
  }
}

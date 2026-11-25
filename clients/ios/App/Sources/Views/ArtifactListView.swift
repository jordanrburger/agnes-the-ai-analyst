import AgnesCore
import Observation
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

  private(set) var rows: [ArtifactSummary] = []
  private(set) var phase: Phase = .loading
  private(set) var loadingMore = false
  private(set) var searched = false
  private(set) var refreshing = false
  private(set) var unreachable = false
  private var total = 0
  private var nextOffset = 0
  private var scope: ListScope = .all
  private var query = ""
  private var generation = 0

  var hasMore: Bool { nextOffset < total }

  func shows(scope: ListScope, query: String) -> Bool {
    phase == .loaded && self.scope == scope && self.query == query
  }

  func reload(api: AgnesAPI, scope: ListScope, query: String, onUnauthorized: () -> Void) async {
    generation += 1
    let current = generation
    loadingMore = false
    unreachable = false
    if rows.isEmpty || phase != .loaded { phase = .loading } else { refreshing = true }
    defer { if current == generation { refreshing = false } }
    do {
      let page = try await api.artifacts(scope: scope, query: query, offset: 0, limit: Self.pageSize)
      guard current == generation else { return }
      self.scope = scope
      self.query = query
      rows = page.rows
      total = page.total
      nextOffset = page.received
      searched = !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      phase = .loaded
    } catch {
      guard current == generation, !Task.isCancelled else { return }
      handle(error, onUnauthorized: onUnauthorized)
    }
  }

  func loadMore(api: AgnesAPI, onUnauthorized: () -> Void) async {
    guard phase == .loaded, !refreshing, hasMore, !loadingMore else { return }
    let current = generation
    let offset = nextOffset
    loadingMore = true
    defer { if current == generation { loadingMore = false } }
    do {
      let page = try await api.artifacts(scope: scope, query: query, offset: offset, limit: Self.pageSize)
      guard current == generation, offset == nextOffset else { return }
      let known = Set(rows.map(\.id))
      rows += page.rows.filter { !known.contains($0.id) }
      total = page.total
      nextOffset += page.received
      if page.received == 0 { total = nextOffset }
    } catch APIError.unauthorized {
      onUnauthorized()
    } catch {
      return
    }
  }

  private func handle(_ error: Error, onUnauthorized: () -> Void) {
    let apiError = error as? APIError ?? .transport(error.localizedDescription)
    if case .transport = apiError { unreachable = true }
    if apiError == .unauthorized {
      onUnauthorized()
    } else {
      phase = .failed(apiError.userMessage)
    }
  }
}

struct ArtifactListView: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  let loader: CoverLoader?
  @State private var model = ArtifactListModel()
  @State private var path: [ScreenRoute] = []
  @State private var shelf = ArtifactShelf()
  @State private var query = ""
  @State private var removing: String?
  @State private var waiting: [String: Int] = [:]
  @State private var confirmingSignOut = false
  @State private var signingOut = false

  var body: some View {
    ListDetailView(
      path: $path, firstRow: scope == .saved ? (savedRows.first ?? recentRows.first)?.id : model.rows.first?.id, emptyText: PhoneText.pickArtifact, emptySymbol: "doc.text"
    ) {
      List {
        Section {
          ArtifactScopePicker(scopes: scopes, scope: Binding(get: { scope }, set: { choose($0) }))
            .listRowBackground(Color.clear)
            .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
        }
        if scope == .saved { savedList } else { content }
      }
      .listStyle(.insetGrouped)
      .confirmationDialog(
        OfflineText.removeTitle, isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }),
        titleVisibility: .visible, presenting: removing
      ) { id in
        Button(OfflineText.remove, role: .destructive) { app.offline.remove(id, origin: session.origin) }
        Button(PhoneText.cancel, role: .cancel) {}
      } message: { _ in
        Text(OfflineText.removeMessage)
      }
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .navigationTitle(PhoneText.artifactsTitle)
      .searchable(text: $query, prompt: PhoneText.searchArtifacts)
      .refreshable { await reload() }
      .onAppear(perform: readWaiting)
      .onChange(of: path) { _, _ in readWaiting() }
      .onChange(of: scope) { _, _ in readWaiting() }
      .task(id: ReloadKey(scope: scope, query: query)) {
        guard case .list(let listed) = scope, !model.shows(scope: listed, query: query) else { return }
        if !query.isEmpty {
          try? await Task.sleep(for: .milliseconds(300))
          guard !Task.isCancelled else { return }
        }
        await reload()
      }
      .onChange(of: app.offline.listsSaved(session.origin)) { _, lists in
        if !lists, scope == .saved { scopeBeforeOffline == nil ? choose(.list(.all)) : shelf.retry() }
      }
      .onChange(of: app.offline.network.reachable) { _, reachable in
        if reachable { shelf.recovered() } else { showSavedWhileOffline() }
      }
      .task(id: RecoveryKey(waiting: scopeBeforeOffline != nil, active: app.sceneActive)) { await waitForServer() }
      .toolbar {
        AccountToolbar(session: session, confirmingSignOut: $confirmingSignOut, signingOut: signingOut)
      }
    } detail: { route in
      if let api = app.api, case .artifact(let artifact) = route {
        ArtifactScreen(route: artifact, api: api)
      }
    }
    .environment(\.pushArtifact) { route in path.append(.artifact(route)) }
    .tint(Paper.action)
    .signOutConfirmation(isPresented: $confirmingSignOut, signingOut: $signingOut)
  }

  private var scopes: [ArtifactScope] {
    ArtifactScope.lists + (app.offline.listsSaved(session.origin) ? [.saved] : [])
  }

  private var savedRows: [SavedRow] { rows(app.offline.saved(session.origin)) }

  private var recentRows: [SavedRow] { rows(app.offline.recent(session.origin)) }

  private func rows(_ copies: [OfflineCopy]) -> [SavedRow] {
    let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
    return copies
      .filter { term.isEmpty || $0.manifest.facts.title.localizedCaseInsensitiveContains(term) }
      .map(SavedRow.init)
  }

  private func readWaiting() {
    let drafts = app.api.flatMap { app.commentDrafts(for: $0) }?.waiting ?? []
    waiting = drafts.reduce(into: [:]) { $0[$1.place.artifactID, default: 0] += 1 }
  }

  private func waitForServer() async {
    guard app.sceneActive else { return }
    while !Task.isCancelled, let before = scopeBeforeOffline, let api = app.api {
      do {
        _ = try await api.artifacts(scope: .all, query: "", offset: 0, limit: 1)
        guard !Task.isCancelled, scopeBeforeOffline == before else { return }
        shelf.recovered()
        return
      } catch APIError.unauthorized {
        app.expire(rejecting: api)
        return
      } catch {
        try? await Task.sleep(for: .seconds(30))
      }
    }
  }

  private var scope: ArtifactScope { shelf.scope }

  private var scopeBeforeOffline: ArtifactScope? { shelf.before }

  private func choose(_ next: ArtifactScope) { shelf.choose(next) }

  private func showSavedWhileOffline() {
    shelf.dropped(hasCopies: !app.offline.copies(origin: session.origin).isEmpty)
  }

  @ViewBuilder
  private var savedList: some View {
    if scopeBeforeOffline != nil {
      Text(OfflineText.offlineList)
        .font(.footnote)
        .foregroundStyle(Paper.infoInk)
        .listRowBackground(Paper.infoBackground)
    }
    let saved = savedRows
    let recent = recentRows
    if saved.isEmpty, recent.isEmpty {
      if query.isEmpty {
        ListMessage(title: OfflineText.emptyTitle, message: OfflineText.emptyBody).listRowBackground(Color.clear)
      } else {
        ListMessage(title: nil, message: OfflineText.noMatches, actionTitle: PhoneText.clearSearch) { query = "" }
          .listRowBackground(Color.clear)
      }
    }
    if !saved.isEmpty { savedSection(OfflineText.savedByYou, saved) }
    if !recent.isEmpty { savedSection(OfflineText.recentlyRead, recent) }
  }

  private func savedSection(_ title: String, _ rows: [SavedRow]) -> some View {
    Section {
      ForEach(rows) { row in savedRow(row) }
    } header: {
      Text(title).foregroundStyle(Paper.textMuted)
    }
  }

  private func savedRow(_ row: SavedRow) -> some View {
    let manifest = row.copy.manifest
    let route = ArtifactRoute(id: row.id, title: manifest.facts.title, pageID: manifest.landing)
    let activity = app.offline.activity(row.id, origin: session.origin)
    return ListDetailRow(route: .artifact(route), selected: path.first?.artifactID == row.id) {
      path = [.artifact(route)]
    } label: {
      OfflineRow(
        copy: row.copy, activity: activity, kept: app.offline.kept(row.id, origin: session.origin),
        waiting: waiting[row.id] ?? 0, space: app.offline.spaceSave(row.id, origin: session.origin)
      )
      .keepsListPlace(row.id)
    }
    .offlineRowActions(row.id, origin: session.origin, edge: .trailing, removing: $removing)
  }

  @ViewBuilder
  private var content: some View {
    switch model.phase {
    case .loading:
      ForEach(0..<6, id: \.self) { _ in
        SkeletonRow().listRowBackground(Paper.surface)
      }
    case .failed(let message):
      ListMessage(
        title: nil, message: "\(PhoneText.loadFailed) \(message)", tone: Paper.dangerInk,
        actionTitle: PhoneText.tryAgain
      ) { Task { await reload() } }
      .listRowBackground(Color.clear)
    case .loaded:
      if model.refreshing {
        SearchProgressRow().listRowBackground(Color.clear)
      }
      if model.rows.isEmpty {
        if model.searched {
          ListMessage(title: nil, message: PhoneText.noArtifactMatches, actionTitle: PhoneText.clearSearch) {
            query = ""
          }
          .listRowBackground(Color.clear)
        } else {
          ListMessage(title: PhoneText.artifactsEmptyTitle, message: PhoneText.artifactsEmptyBody)
            .listRowBackground(Color.clear)
        }
      } else {
        ForEach(model.rows) { row in
          ListDetailRow(
            route: .artifact(ArtifactRoute(id: row.id, title: row.title)),
            selected: path.first?.artifactID == row.id
          ) {
            path = [.artifact(ArtifactRoute(id: row.id, title: row.title))]
          } label: {
            ArtifactRowView(
              row: row, loader: loader, searching: model.searched,
              copy: app.offline.copy(row.id, origin: session.origin),
              activity: app.offline.activity(row.id, origin: session.origin),
              space: app.offline.spaceSave(row.id, origin: session.origin)
            )
            .keepsListPlace(row.id)
          }
          .offlineRowActions(row.id, origin: session.origin, edge: .leading, removing: $removing)
          .opacity(model.refreshing ? 0.5 : 1)
          .onAppear {
            if row.id == model.rows.last?.id { Task { await loadMore() } }
          }
        }
        if model.loadingMore {
          SkeletonRow().listRowBackground(Paper.surface)
        }
      }
    }
  }

  private func reload() async {
    guard let api = app.api else { return }
    app.offline.clearRefusals(session.origin)
    guard case .list(let listed) = scope else {
      if scopeBeforeOffline != nil {
        shelf.retry()
      } else {
        await app.offline.verifyDue()
      }
      return
    }
    await model.reload(api: api, scope: listed, query: query, onUnauthorized: { app.expire(rejecting: api) })
    if model.unreachable { showSavedWhileOffline() } else { shelf.recovered() }
  }

  private func loadMore() async {
    guard let api = app.api else { return }
    await model.loadMore(api: api, onUnauthorized: { app.expire(rejecting: api) })
  }
}

struct ArtifactShelf: Equatable {
  private(set) var scope: ArtifactScope = .list(.all)
  private(set) var before: ArtifactScope?
  private var declined = false

  mutating func choose(_ next: ArtifactScope) {
    if before != nil { declined = true }
    before = nil
    scope = next
  }

  mutating func dropped(hasCopies: Bool) {
    guard hasCopies, scope != .saved, !declined else { return }
    before = scope
    scope = .saved
  }

  mutating func retry() {
    if let before { scope = before }
    before = nil
  }

  mutating func recovered() {
    retry()
    declined = false
  }
}

enum ArtifactScope: Hashable {
  case list(ListScope)
  case saved

  static let lists: [ArtifactScope] = ListScope.allCases.map(ArtifactScope.list)

  var title: String {
    switch self {
    case .list(let scope): scope.title
    case .saved: OfflineText.scope
    }
  }
}

private struct SavedRow: Identifiable {
  let copy: OfflineCopy

  var id: String { copy.manifest.artifactID }
}

private struct ArtifactScopePicker: View {
  let scopes: [ArtifactScope]
  @Binding var scope: ArtifactScope

  var body: some View {
    ViewThatFits(in: .horizontal) {
      ArtifactScopeSegments(scopes: scopes, scope: $scope).frame(maxWidth: .infinity)
      Picker(PhoneText.scopePicker, selection: $scope) {
        ForEach(scopes, id: \.self) { scope in
          Text(scope.title).tag(scope)
        }
      }
      .pickerStyle(.menu)
    }
  }
}

private struct ArtifactScopeSegments: UIViewRepresentable {
  let scopes: [ArtifactScope]
  @Binding var scope: ArtifactScope

  func makeCoordinator() -> Coordinator { Coordinator() }

  func makeUIView(context: Context) -> UISegmentedControl {
    let control = UISegmentedControl(items: scopes.map(\.title))
    context.coordinator.scopes = scopes
    control.apportionsSegmentWidthsByContent = true
    control.accessibilityLabel = PhoneText.scopePicker
    control.addTarget(context.coordinator, action: #selector(Coordinator.changed(_:)), for: .valueChanged)
    return control
  }

  func updateUIView(_ control: UISegmentedControl, context: Context) {
    context.coordinator.choose = { scope = $0 }
    if context.coordinator.scopes != scopes {
      context.coordinator.scopes = scopes
      control.removeAllSegments()
      for (index, scope) in scopes.enumerated() {
        control.insertSegment(withTitle: scope.title, at: index, animated: false)
      }
      control.invalidateIntrinsicContentSize()
    }
    control.selectedSegmentIndex = scopes.firstIndex(of: scope) ?? UISegmentedControl.noSegment
  }

  @MainActor
  final class Coordinator: NSObject {
    var scopes: [ArtifactScope] = []
    var choose: (ArtifactScope) -> Void = { _ in }

    @objc func changed(_ control: UISegmentedControl) {
      guard scopes.indices.contains(control.selectedSegmentIndex) else { return }
      choose(scopes[control.selectedSegmentIndex])
    }
  }
}

private struct RecoveryKey: Equatable {
  let waiting: Bool
  let active: Bool
}

private struct ReloadKey: Equatable {
  let scope: ArtifactScope
  let query: String
}

struct ArtifactRowView: View {
  let row: ArtifactSummary
  let loader: CoverLoader?
  let searching: Bool
  var copy: OfflineCopy?
  var activity: OfflineActivity?
  var space: OfflineSpaceSave?

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      CoverTile(loader: loader, coverURL: row.coverURL, kind: .page)
      VStack(alignment: .leading, spacing: 3) {
        Text(row.title)
          .font(.system(size: 15, weight: .semibold))
          .foregroundStyle(Paper.text)
          .lineLimit(2)
        if searching, let section = row.section {
          Text(PhoneText.inSection(sectionTitle(section)))
            .font(.footnote.weight(.medium))
            .foregroundStyle(Paper.textSecondary)
            .lineLimit(1)
        }
        if searching, let snippet = row.snippet {
          Text(Self.attributed(snippet))
            .font(.footnote)
            .foregroundStyle(Paper.textSecondary)
            .lineLimit(3)
        }
        Text(metaLine([row.isSpace ? PhoneText.space : nil, row.ownerName, RelativeStamp.text(row.updatedAt)]))
          .font(.system(size: 13))
          .foregroundStyle(Paper.textMuted)
          .lineLimit(1)
        OfflineRowNote(activity: activity)
        OfflineSpaceNote(space: space)
      }
      Spacer(minLength: 0)
      if let copy { OfflineMark(copy: copy) }
    }
    .padding(.vertical, 4)
    .accessibilityElement(children: .combine)
  }

  private func sectionTitle(_ section: SearchSection) -> String {
    metaLine([section.pageTitle, section.heading.isEmpty ? nil : section.heading])
  }

  static func attributed(_ snippet: String) -> AttributedString {
    var out = AttributedString()
    for run in SearchSnippet.runs(snippet) {
      var part = AttributedString(run.text)
      if run.marked {
        part.inlinePresentationIntent = .stronglyEmphasized
        part.foregroundColor = Paper.text
      }
      out += part
    }
    return out
  }
}

import AgnesCore
import Observation
import SwiftUI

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
  @State private var scope: ListScope = .all
  @State private var query = ""
  @State private var confirmingSignOut = false
  @State private var signingOut = false

  var body: some View {
    ListDetailView(
      path: $path, firstRow: model.rows.first?.id, emptyText: PhoneText.pickArtifact, emptySymbol: "doc.text"
    ) {
      List {
        Section {
          ScopePicker(scope: $scope)
            .listRowBackground(Color.clear)
            .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
        }
        content
      }
      .listStyle(.insetGrouped)
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .navigationTitle(PhoneText.artifactsTitle)
      .searchable(text: $query, prompt: PhoneText.searchArtifacts)
      .refreshable { await reload() }
      .task(id: ReloadKey(scope: scope, query: query)) {
        guard !model.shows(scope: scope, query: query) else { return }
        if !query.isEmpty {
          try? await Task.sleep(for: .milliseconds(300))
          guard !Task.isCancelled else { return }
        }
        await reload()
      }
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
            ArtifactRowView(row: row, loader: loader, searching: model.searched).keepsListPlace(row.id)
          }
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
    await model.reload(api: api, scope: scope, query: query, onUnauthorized: { app.expire(rejecting: api) })
  }

  private func loadMore() async {
    guard let api = app.api else { return }
    await model.loadMore(api: api, onUnauthorized: { app.expire(rejecting: api) })
  }
}

private struct ReloadKey: Equatable {
  let scope: ListScope
  let query: String
}

struct ArtifactRowView: View {
  let row: ArtifactSummary
  let loader: CoverLoader?
  let searching: Bool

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
      }
      Spacer(minLength: 0)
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

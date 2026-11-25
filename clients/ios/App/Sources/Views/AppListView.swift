import AgnesCore
import Observation
import SwiftUI
import UIKit

@MainActor
@Observable
final class AppListModel {
  enum Phase: Equatable {
    case loading
    case loaded
    case failed(String)
  }

  private(set) var rows: [DataAppSummary] = []
  private(set) var phase: Phase = .loading
  private(set) var searched = false
  private(set) var refreshing = false
  private var generation = 0
  private var key: String?

  func shows(_ key: String) -> Bool {
    phase == .loaded && self.key == key
  }

  func reload(api: AgnesAPI, scope: ListScope, query: String, onUnauthorized: () -> Void) async {
    generation += 1
    let current = generation
    if rows.isEmpty || phase != .loaded { phase = .loading } else { refreshing = true }
    defer { if current == generation { refreshing = false } }
    do {
      let apps = try await api.dataApps(scope: scope, query: query)
      guard current == generation else { return }
      rows = apps
      key = "\(scope.rawValue)|\(query)"
      searched = !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
      phase = .loaded
    } catch {
      guard current == generation, !Task.isCancelled else { return }
      let apiError = error as? APIError ?? .transport(error.localizedDescription)
      if apiError == .unauthorized {
        onUnauthorized()
      } else if apiError.isServerAway, phase == .loaded, key == "\(scope.rawValue)|\(query)" {
        return
      } else {
        phase = .failed(apiError.userMessage)
      }
    }
  }
}

struct AppListView: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  let loader: CoverLoader?
  @State private var model = AppListModel()
  @State private var scope: ListScope = .all
  @State private var query = ""
  @State private var confirmingSignOut = false
  @State private var signingOut = false

  var body: some View {
    NavigationStack {
      List {
        Section {
          ScopePicker(scope: $scope)
            .listRowBackground(Color.clear)
            .listRowInsets(EdgeInsets(top: 4, leading: 0, bottom: 4, trailing: 0))
        }
        content
      }
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .navigationTitle(PhoneText.appsTitle)
      .searchable(text: $query, prompt: PhoneText.searchApps)
      .serverBanner(shown: model.phase == .loaded)
      .refreshable { await reload() }
      .onServerReturn(visible: app.tab == .apps) { Task { await reload() } }
      .task(id: "\(scope.rawValue)|\(query)") {
        guard !model.shows("\(scope.rawValue)|\(query)") else { return }
        if !query.isEmpty {
          try? await Task.sleep(for: .milliseconds(300))
          guard !Task.isCancelled else { return }
        }
        await reload()
      }
      .toolbar {
        AccountToolbar(session: session, confirmingSignOut: $confirmingSignOut, signingOut: signingOut)
      }
      .signOutConfirmation(isPresented: $confirmingSignOut, signingOut: $signingOut)
    }
    .tint(Paper.action)
  }

  @ViewBuilder
  private var content: some View {
    switch model.phase {
    case .loading:
      ForEach(0..<6, id: \.self) { _ in
        SkeletonRow().listRowBackground(Paper.surface)
      }
    case .failed(let message):
      LoadFailure(message: message) { Task { await reload() } }
      .listRowBackground(Color.clear)
    case .loaded:
      if model.refreshing {
        SearchProgressRow().listRowBackground(Color.clear)
      }
      if model.rows.isEmpty {
        if model.searched {
          ListMessage(title: nil, message: PhoneText.noAppMatches, actionTitle: PhoneText.clearSearch) {
            query = ""
          }
          .listRowBackground(Color.clear)
        } else {
          ListMessage(title: PhoneText.appsEmptyTitle, message: PhoneText.appsEmptyBody)
            .listRowBackground(Color.clear)
        }
      } else {
        ForEach(model.rows) { row in
          let target = openURL(row)
          Button {
            if let target { UIApplication.shared.open(target) }
          } label: {
            AppRowView(row: row, loader: loader, openable: target != nil)
          }
          .disabled(target == nil)
          .accessibilityHint(hint(row, target: target))
          .listRowBackground(Paper.surface)
          .opacity(model.refreshing ? 0.5 : 1)
        }
      }
    }
  }

  private func hint(_ row: DataAppSummary, target: URL?) -> String {
    if target != nil { return PhoneText.appOpensInSafari }
    return row.reachable ? PhoneText.appNotHttps : PhoneText.appUnavailable(row.stateLabel)
  }

  private func openURL(_ row: DataAppSummary) -> URL? {
    guard row.reachable, let raw = row.url else { return nil }
    return app.api?.resolve(raw)
  }

  private func reload() async {
    guard let api = app.api else { return }
    await model.reload(api: api, scope: scope, query: query, onUnauthorized: { app.expire(rejecting: api) })
  }
}

struct AppRowView: View {
  let row: DataAppSummary
  let loader: CoverLoader?
  let openable: Bool

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      CoverTile(loader: loader, coverURL: row.coverURL, kind: .app)
        .opacity(openable ? 1 : 0.55)
      VStack(alignment: .leading, spacing: 3) {
        Text(row.name)
          .font(.system(size: 15, weight: .semibold))
          .foregroundStyle(openable ? Paper.text : Paper.textMuted)
          .lineLimit(2)
        if let description = row.description {
          Text(description)
            .font(.subheadline)
            .foregroundStyle(openable ? Paper.textSecondary : Paper.textMuted)
            .lineLimit(2)
        }
        Text(metaLine([row.ownerName, row.stateLabel]))
          .font(.system(size: 13))
          .foregroundStyle(Paper.textMuted)
          .lineLimit(1)
      }
      Spacer(minLength: 0)
      if openable {
        Image(systemName: "arrow.up.right")
          .font(.footnote.weight(.semibold))
          .foregroundStyle(Paper.textMuted)
          .accessibilityHidden(true)
      }
    }
    .padding(.vertical, 4)
    .contentShape(Rectangle())
    .accessibilityElement(children: .combine)
  }
}

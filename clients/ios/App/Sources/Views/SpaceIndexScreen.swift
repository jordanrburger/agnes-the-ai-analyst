import AgnesCore
import Observation
import SwiftUI
import UIKit

@MainActor
@Observable
final class SpaceIndexModel {
  enum Phase: Equatable {
    case loading
    case loaded
    case failed(String)
  }

  static let pageSize = 50
  static let maxSkippedPages = 5

  private(set) var groups: [SpaceIndexGroup] = []
  private(set) var phase: Phase = .loading
  private(set) var loadingMore = false
  private(set) var refreshing = false
  private var nextOffset: Int?
  private var generation = 0

  var isEmpty: Bool { groups.allSatisfy { $0.items.isEmpty } }
  var lastItemID: String? { groups.last?.items.last?.id }
  private var itemCount: Int { groups.reduce(0) { $0 + $1.items.count } }

  func reload(api: AgnesAPI, spaceID: String, onUnauthorized: () -> Void) async {
    generation += 1
    let current = generation
    loadingMore = false
    if groups.isEmpty || phase != .loaded { phase = .loading } else { refreshing = true }
    defer { if current == generation { refreshing = false } }
    do {
      let page = try await api.spaceIndex(id: spaceID, offset: 0, limit: Self.pageSize)
      guard current == generation, !Task.isCancelled else { return }
      groups = page.groups
      nextOffset = page.nextOffset
      phase = .loaded
    } catch {
      guard current == generation, !Task.isCancelled else { return }
      let apiError = error as? APIError ?? .transport(error.localizedDescription)
      if apiError == .unauthorized {
        onUnauthorized()
      } else if apiError.isServerAway, phase == .loaded {
        return
      } else {
        phase = .failed(apiError.userMessage)
      }
    }
  }

  func loadMore(api: AgnesAPI, spaceID: String, onUnauthorized: () -> Void) async {
    guard phase == .loaded, !refreshing, !loadingMore, nextOffset != nil else { return }
    let current = generation
    loadingMore = true
    defer { if current == generation { loadingMore = false } }
    do {
      for _ in 0..<Self.maxSkippedPages {
        guard let offset = nextOffset else { return }
        let before = itemCount
        let page = try await api.spaceIndex(id: spaceID, offset: offset, limit: Self.pageSize)
        guard current == generation, nextOffset == offset, !Task.isCancelled else { return }
        groups = SpaceIndexPage.appending(page.groups, to: groups)
        nextOffset = page.nextOffset.flatMap { $0 > offset ? $0 : nil }
        if itemCount > before { return }
      }
    } catch APIError.unauthorized {
      guard current == generation else { return }
      onUnauthorized()
    } catch {
      return
    }
  }
}

@MainActor
final class SpaceIndexCache {
  private var models: [String: SpaceIndexModel] = [:]

  func model(_ spaceID: String) -> SpaceIndexModel {
    if let model = models[spaceID] { return model }
    let model = SpaceIndexModel()
    models[spaceID] = model
    return model
  }

  func keep(_ spaceIDs: Set<String>) { models = models.filter { spaceIDs.contains($0.key) } }
}

private struct SpaceIndexesKey: EnvironmentKey {
  static let defaultValue: SpaceIndexCache? = nil
}

private struct ShownArtifactsKey: EnvironmentKey {
  static let defaultValue: Set<String> = []
}

extension EnvironmentValues {
  var spaceIndexes: SpaceIndexCache? {
    get { self[SpaceIndexesKey.self] }
    set { self[SpaceIndexesKey.self] = newValue }
  }

  var shownArtifacts: Set<String> {
    get { self[ShownArtifactsKey.self] }
    set { self[ShownArtifactsKey.self] = newValue }
  }
}

struct SpaceIndexScreen: View {
  @Environment(AppModel.self) private var app
  @Environment(\.spaceIndexes) private var indexes
  @Environment(\.opensBeside) private var opensBeside
  @Environment(\.shownArtifacts) private var shownArtifacts
  let spaceID: String
  let api: AgnesAPI
  var stored: OfflineSpaceIndex?
  @State private var removing: String?
  @State private var own = SpaceIndexModel()
  @State private var loader: CoverLoader?

  private var model: SpaceIndexModel { indexes?.model(spaceID) ?? own }

  var body: some View {
    PlacedList(key: "space:" + spaceID) { list }
  }

  private var list: some View {
    List {
      content
    }
    .scrollContentBackground(.hidden)
    .background(Paper.canvas)
    .serverBanner(shown: stored == nil ? model.phase == .loaded : app.offline.network.reachable)
    .refreshable { if stored == nil { await reload() } }
    .onServerReturn {
      loader?.serverReturned()
      if stored == nil { Task { await reload() } }
    }
    .task(id: stored == nil) {
      guard stored == nil else { return }
      if loader == nil { loader = CoverLoader(api: api) }
      guard model.phase != .loaded else { return }
      await reload()
    }
  }

  private var origin: String? { app.offlineOrigin(for: api) }

  @ViewBuilder
  private var content: some View {
    if let stored {
      if stored.items.isEmpty {
        ListMessage(title: nil, message: PhoneText.spaceIndexEmpty).listRowBackground(Color.clear)
      }
      ForEach(stored.groups) { group in
        Section {
          ForEach(group.items) { item in row(item).listRowBackground(background(item)) }
        } header: {
          if let label = group.label { Text(label) }
        }
      }
      if stored.more {
        Text(OfflineText.onlyFirst).font(.footnote).foregroundStyle(Paper.textSecondary).listRowBackground(Color.clear)
      }
    } else {
      online
    }
  }

  @ViewBuilder
  private var online: some View {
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
      if model.isEmpty {
        ListMessage(title: nil, message: PhoneText.spaceIndexEmpty)
          .listRowBackground(Color.clear)
      } else {
        ForEach(model.groups) { group in
          Section {
            ForEach(group.items) { item in
              row(item)
                .listRowBackground(background(item))
                .opacity(model.refreshing ? 0.5 : 1)
                .onAppear {
                  if item.id == model.lastItemID { Task { await loadMore() } }
                }
            }
          } header: {
            if let label = group.label { Text(label) }
          }
        }
        if model.loadingMore {
          SkeletonRow().listRowBackground(Paper.surface)
        }
      }
    }
  }

  private func background(_ item: SpaceIndexItem) -> Color {
    opensBeside != nil && shownArtifacts.contains(item.id) ? Paper.actionTint : Paper.surface
  }

  @ViewBuilder
  private func row(_ item: SpaceIndexItem) -> some View {
    if item.locked, stored != nil {
      SpaceIndexRowView(item: item, loader: nil, canRequest: false)
    } else if item.locked {
      let access = item.requestAccessURL.flatMap(api.resolve)
      Button {
        if let access { UIApplication.shared.open(access) }
      } label: {
        SpaceIndexRowView(item: item, loader: loader, canRequest: access != nil)
      }
      .disabled(access == nil)
    } else if let origin {
      open(item, copy: app.offline.copy(item.id, origin: origin), origin: origin)
        .offlineRowActions(item.id, origin: origin, removing: $removing)
    } else {
      open(item, copy: nil, origin: nil)
    }
  }

  @ViewBuilder
  private func open(_ item: SpaceIndexItem, copy: OfflineCopy?, origin: String?) -> some View {
    let label = SpaceIndexRowView(
      item: item, loader: loader, canRequest: false, copy: copy,
      activity: origin.flatMap { app.offline.activity(item.id, origin: $0) }, stored: stored != nil
    )
    .offlineSwipe(item.id, origin: origin)
    .keepsListPlace(item.id)
    if stored != nil, copy == nil {
      label
    } else {
      let page = stored == nil ? nil : copy?.manifest.landing
      let route = ScreenRoute.artifact(ArtifactRoute(id: item.id, title: item.title, pageID: page))
      if let opensBeside {
        Button { opensBeside(route) } label: { label.contentShape(Rectangle()) }
          .accessibilityAddTraits(shownArtifacts.contains(item.id) ? .isSelected : [])
      } else {
        NavigationLink(value: route) { label }
      }
    }
  }

  private func reload() async {
    await model.reload(api: api, spaceID: spaceID, onUnauthorized: { app.expire(rejecting: api) })
  }

  private func loadMore() async {
    await model.loadMore(api: api, spaceID: spaceID, onUnauthorized: { app.expire(rejecting: api) })
  }
}

struct SpaceIndexRowView: View {
  let item: SpaceIndexItem
  let loader: CoverLoader?
  let canRequest: Bool
  var copy: OfflineCopy?
  var activity: OfflineActivity?
  var stored = false

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      CoverTile(loader: loader, coverURL: item.coverURL, kind: .page)
      VStack(alignment: .leading, spacing: 3) {
        Text(item.title)
          .font(.subheadline.weight(.semibold))
          .foregroundStyle(item.locked ? Paper.textSecondary : Paper.text)
          .lineLimit(2)
        if let summary = item.summary {
          Text(summary)
            .font(.footnote)
            .foregroundStyle(Paper.textSecondary)
            .lineLimit(2)
        }
        if item.locked {
          Text(canRequest ? PhoneText.spaceIndexRequestAccess : PhoneText.spaceIndexLocked)
            .font(.footnote)
            .foregroundStyle(canRequest ? Paper.action : Paper.textMuted)
            .lineLimit(1)
        } else if let stamp = RelativeStamp.text(item.updatedAt) {
          Text(stamp)
            .font(.footnote)
            .foregroundStyle(Paper.textMuted)
            .lineLimit(1)
        }
        if stored, !item.locked, copy == nil {
          Text(OfflineText.notSavedRow).font(.footnote).foregroundStyle(Paper.textMuted)
        }
        OfflineRowNote(activity: activity)
      }
      Spacer(minLength: 0)
      if item.locked {
        Image(systemName: "lock.fill")
          .font(.footnote)
          .foregroundStyle(Paper.textMuted)
          .accessibilityLabel(PhoneText.spaceIndexLocked)
      }
      if let copy { OfflineMark(copy: copy) }
    }
    .padding(.vertical, 4)
    .accessibilityElement(children: .combine)
  }
}

struct SpaceBesideNote: View {
  var body: some View { DetailPlaceholder(text: PhoneText.chooseFromSpace, symbol: "rectangle.stack") }
}

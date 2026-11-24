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

struct SpaceIndexScreen: View {
  @Environment(AppModel.self) private var app
  let spaceID: String
  let api: AgnesAPI
  @State private var model = SpaceIndexModel()
  @State private var loader: CoverLoader?

  var body: some View {
    List {
      content
    }
    .scrollContentBackground(.hidden)
    .background(Paper.canvas)
    .refreshable { await reload() }
    .task {
      if loader == nil { loader = CoverLoader(api: api) }
      guard model.phase != .loaded else { return }
      await reload()
    }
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
      if model.isEmpty {
        ListMessage(title: nil, message: PhoneText.spaceIndexEmpty)
          .listRowBackground(Color.clear)
      } else {
        ForEach(model.groups) { group in
          Section {
            ForEach(group.items) { item in
              row(item)
                .listRowBackground(Paper.surface)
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

  @ViewBuilder
  private func row(_ item: SpaceIndexItem) -> some View {
    if item.locked {
      let access = item.requestAccessURL.flatMap(api.resolve)
      Button {
        if let access { UIApplication.shared.open(access) }
      } label: {
        SpaceIndexRowView(item: item, loader: loader, canRequest: access != nil)
      }
      .disabled(access == nil)
    } else {
      NavigationLink(value: ScreenRoute.artifact(ArtifactRoute(id: item.id, title: item.title))) {
        SpaceIndexRowView(item: item, loader: loader, canRequest: false)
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

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      CoverTile(loader: loader, coverURL: item.coverURL, kind: .page)
      VStack(alignment: .leading, spacing: 3) {
        Text(item.title)
          .font(.system(size: 15, weight: .semibold))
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
            .font(.system(size: 13))
            .foregroundStyle(canRequest ? Paper.action : Paper.textMuted)
            .lineLimit(1)
        } else if let stamp = RelativeStamp.text(item.updatedAt) {
          Text(stamp)
            .font(.system(size: 13))
            .foregroundStyle(Paper.textMuted)
            .lineLimit(1)
        }
      }
      Spacer(minLength: 0)
      if item.locked {
        Image(systemName: "lock.fill")
          .font(.footnote)
          .foregroundStyle(Paper.textMuted)
          .accessibilityLabel(PhoneText.spaceIndexLocked)
      }
    }
    .padding(.vertical, 4)
    .accessibilityElement(children: .combine)
  }
}

import AgnesCore
import Foundation
import Observation

struct NeedsYouItem: Identifiable, Equatable, Sendable {
  let id: String
  let kind: String
  let title: String
  let body: String?
  let url: String?
  let reason: String?
  let createdAt: String?
  let waiting: Bool

  static let questionKind = "agent_question"

  static func decode(_ value: JSONValue) -> NeedsYouItem? {
    guard let id = value["id"]?.stringValue, !id.isEmpty,
      let kind = value["kind"]?.stringValue, !kind.isEmpty
    else { return nil }
    func text(_ key: String) -> String? {
      value[key]?.stringValue.flatMap { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0 }
    }
    let resolved = text("resolved_at") != nil
    return NeedsYouItem(
      id: id, kind: kind,
      title: text("title") ?? PhoneText.untitled,
      body: text("body"),
      url: text("url"),
      reason: text("reason"),
      createdAt: text("created_at"),
      waiting: (value["needs_you"]?.boolValue ?? true) && !resolved)
  }
}

enum NeedsYouCount {
  static func newItems(_ value: JSONValue) -> Int? {
    value["needs_you_new"]?.intValue.map { max($0, 0) }
  }
}

struct NeedsYouPage: Equatable, Sendable {
  let items: [NeedsYouItem]
  let nextCursor: String?

  static func decode(_ value: JSONValue) -> NeedsYouPage {
    let cursor = value["next_cursor"]?.stringValue
    return NeedsYouPage(
      items: (value["items"]?.arrayValue ?? []).compactMap(NeedsYouItem.decode).filter(\.waiting),
      nextCursor: cursor?.isEmpty == false ? cursor : nil)
  }

  static func appending(_ items: [NeedsYouItem], to existing: [NeedsYouItem]) -> [NeedsYouItem] {
    var known = Set(existing.map(\.id))
    return existing + items.filter { known.insert($0.id).inserted }
  }
}

enum NeedsYouAction: Equatable {
  case artifact(ArtifactLink, URL)
  case web(URL)
  case unavailable

  static let webOnlyKinds: Set<String> = [
    NeedsYouItem.questionKind, "artifact_access_request", "artifact_ownership_offer",
  ]
  static let webOnlyFragments: Set<String> = ["access-requests"]

  static func of(_ item: NeedsYouItem, api: AgnesAPI) -> NeedsYouAction {
    guard let raw = item.url, let url = api.resolve(raw) else {
      return api.resolve(Vocabulary.Path.inbox).map(NeedsYouAction.web) ?? .unavailable
    }
    guard !webOnlyKinds.contains(item.kind), let link = ArtifactLink.classify(url, origin: api.origin),
      !webOnlyFragments.contains(link.fragment ?? "")
    else { return .web(url) }
    return .artifact(link, url)
  }
}

@MainActor
@Observable
final class NeedsYouModel {
  enum Phase: Equatable {
    case loading
    case loaded
    case failed(String)
  }

  static let maxEmptyPages = 5
  static let pageSize = 100
  static let seenAttempts = 2

  private(set) var items: [NeedsYouItem] = []
  private(set) var phase: Phase = .loading
  private(set) var count = 0
  private(set) var loadingMore = false
  @ObservationIgnored private var nextCursor: String?
  @ObservationIgnored private var generation = 0
  @ObservationIgnored private var countSerial = 0

  var hasMore: Bool { nextCursor != nil }

  func reload(api: any NeedsYouBackend, onUnauthorized: () -> Void) async -> Int? {
    generation += 1
    let current = generation
    loadingMore = false
    do {
      let page = try await api.needsYou(before: nil, limit: Self.pageSize)
      guard current == generation else { return nil }
      items = page.items
      nextCursor = page.nextCursor
      phase = .loaded
    } catch APIError.unauthorized {
      guard current == generation else { return nil }
      onUnauthorized()
      return nil
    } catch {
      guard current == generation, !Task.isCancelled else { return nil }
      let apiError = error as? APIError ?? .transport(error.localizedDescription)
      if items.isEmpty || phase != .loaded { phase = .failed(apiError.userMessage) }
      return nil
    }
    return await refreshCount(api: api, onUnauthorized: onUnauthorized)
  }

  func markSeen(
    api: any NeedsYouBackend, stillShowing: () -> Bool, onUnauthorized: () -> Void
  ) async -> Int? {
    var latest: Int?
    for _ in 0..<Self.seenAttempts {
      guard stillShowing(), !Task.isCancelled else { return latest }
      do {
        try await api.markNeedsYouSeen()
      } catch APIError.unauthorized {
        onUnauthorized()
        return latest
      } catch {
        return latest
      }
      latest = await refreshCount(api: api, onUnauthorized: onUnauthorized)
      guard let remaining = latest, remaining > 0 else { return latest }
    }
    return latest
  }

  private func refreshCount(api: any NeedsYouBackend, onUnauthorized: () -> Void) async -> Int? {
    countSerial += 1
    let current = countSerial
    do {
      let total = try await api.needsYouNewCount()
      guard current == countSerial, let total else { return nil }
      count = total
      return total
    } catch APIError.unauthorized {
      guard current == countSerial else { return nil }
      onUnauthorized()
      return nil
    } catch {
      return nil
    }
  }

  func loadMore(api: any NeedsYouBackend, onUnauthorized: () -> Void) async {
    guard phase == .loaded, !loadingMore, nextCursor != nil else { return }
    let current = generation
    loadingMore = true
    defer { if current == generation { loadingMore = false } }
    do {
      for _ in 0..<Self.maxEmptyPages {
        guard let cursor = nextCursor else { return }
        let before = items.count
        let page = try await api.needsYou(before: cursor, limit: Self.pageSize)
        guard current == generation, nextCursor == cursor, !Task.isCancelled else { return }
        items = NeedsYouPage.appending(page.items, to: items)
        nextCursor = page.nextCursor == cursor ? nil : page.nextCursor
        if items.count > before { return }
      }
    } catch APIError.unauthorized {
      guard current == generation else { return }
      onUnauthorized()
    } catch {
      return
    }
  }
}

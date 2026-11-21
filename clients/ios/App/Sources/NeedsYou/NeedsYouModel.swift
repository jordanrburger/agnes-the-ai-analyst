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

enum NeedsYouAction: Equatable {
  case conversation(sessionID: String)
  case artifact(ArtifactLink, URL)
  case web(URL)
  case unavailable

  static func of(_ item: NeedsYouItem, api: AgnesAPI) -> NeedsYouAction {
    guard let raw = item.url, let url = api.resolve(raw) else {
      return api.resolve(Vocabulary.Path.inbox).map(NeedsYouAction.web) ?? .unavailable
    }
    if item.kind == NeedsYouItem.questionKind, let session = conversationSession(url, origin: api.origin) {
      return .conversation(sessionID: session)
    }
    if let link = ArtifactLink.classify(url, origin: api.origin) {
      return .artifact(link, url)
    }
    return .web(url)
  }

  static func conversationSession(_ url: URL, origin: URL) -> String? {
    guard RedirectGuard.sameOrigin(url, origin), url.path == "/chat",
      let items = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems,
      let session = items.first(where: { $0.name == "session" })?.value, !session.isEmpty
    else { return nil }
    return session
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

  private(set) var items: [NeedsYouItem] = []
  private(set) var phase: Phase = .loading
  private(set) var count = 0
  @ObservationIgnored private var generation = 0

  func reload(api: AgnesAPI, onUnauthorized: () -> Void) async -> Int? {
    generation += 1
    let current = generation
    do {
      let rows = try await api.needsYou()
      let total = try? await api.needsYouCount()
      guard current == generation else { return nil }
      items = rows
      count = max(total ?? rows.count, 0)
      phase = .loaded
      return count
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
  }
}

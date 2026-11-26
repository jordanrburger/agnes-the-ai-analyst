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
  var targetType: String? = nil
  var targetID: String? = nil
  var resolved = false
  var read = false
  var visibleAfter: String? = nil

  var arrivedAt: Date? {
    [createdAt, visibleAfter].compactMap { $0.flatMap(RelativeStamp.parse) }.max()
  }

  static let questionKind = "agent_question"
  static let chatApprovalKind = "chat_approval"
  static let chatQuestionKind = "chat_question"
  static let chatCardKinds: Set<String> = [chatApprovalKind, chatQuestionKind]
  static let chatCardTarget = "chat_card"

  var chatSessionID: String? { chatCard?.sessionID }

  var chatRequestID: String? { chatCard?.requestID }

  private var chatCard: (sessionID: String, requestID: String)? {
    guard Self.chatCardKinds.contains(kind), targetType == Self.chatCardTarget, let targetID else { return nil }
    let parts = targetID.split(separator: ":", omittingEmptySubsequences: false).map(String.init)
    guard parts.count == 3, !parts[2].isEmpty,
      parts[1] == kind || "chat_\(parts[1])" == kind,
      Self.isSessionID(parts[0])
    else { return nil }
    return (parts[0], parts[2])
  }

  static func isSessionID(_ value: String) -> Bool {
    !value.isEmpty && value.count <= 128
      && value.unicodeScalars.allSatisfy { ($0.isASCII && CharacterSet.alphanumerics.contains($0)) || $0 == "-" || $0 == "_" }
  }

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
      waiting: (value["needs_you"]?.boolValue ?? true) && !resolved,
      targetType: text("target_type"),
      targetID: text("target_id"),
      resolved: resolved,
      read: text("read_at") != nil,
      visibleAfter: text("visible_after"))
  }
}

struct NeedsYouCountReading: Equatable, Sendable {
  let count: Int
  var asOf: Int64? = nil
  var unseen: Int? = nil
  var reportsBadge = false

  var hasUnseen: Bool { max(count, unseen ?? 0) > 0 }
}

enum NeedsYouCount {
  static func newItems(_ value: JSONValue) -> Int? {
    (value["needs_you_badge"]?.intValue ?? value["needs_you_new"]?.intValue).map { max($0, 0) }
  }

  static func reading(_ value: JSONValue) -> NeedsYouCountReading? {
    guard let count = newItems(value) else { return nil }
    let asOf = value["needs_you_new_as_of"]?.intValue.flatMap { $0 > 0 ? Int64($0) : nil }
    return NeedsYouCountReading(
      count: count, asOf: asOf, unseen: value["needs_you_new"]?.intValue,
      reportsBadge: value["needs_you_badge"]?.intValue != nil)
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

enum NeedsYouMarks {
  static let queueKind = "admin_queue"

  static func isRollUp(_ item: NeedsYouItem) -> Bool {
    guard item.kind == queueKind else { return false }
    return item.targetType == queueKind || (item.targetType != nil && item.targetType == item.targetID)
  }

  static func rows(_ items: [NeedsYouItem], count: Int, lastSeen: Date) -> Set<String> {
    let arrivals = items.compactMap { item -> (id: String, at: Date)? in
      guard !isRollUp(item), let at = item.arrivedAt, at > lastSeen else { return nil }
      return (item.id, at)
    }
    return Set(arrivals.sorted { $0.at > $1.at }.prefix(max(0, count)).map(\.id))
  }
}

struct NeedsYouSeenStore {
  static let prefix = "needsYouSeen."
  let defaults: UserDefaults

  private func key(_ session: AuthSession) -> String {
    Self.prefix + session.origin + "|" + session.email.lowercased()
  }

  func load(_ session: AuthSession) -> Date? {
    defaults.object(forKey: key(session)) as? Date
  }

  func save(_ date: Date, for session: AuthSession) {
    if let stored = load(session), stored >= date { return }
    defaults.set(date, forKey: key(session))
  }
}

enum NeedsYouAction: Equatable {
  case artifact(ArtifactLink, URL)
  case web(URL)
  case conversation(String, requestID: String?)
  case unavailable

  static let webOnlyKinds: Set<String> = [
    NeedsYouItem.questionKind, "artifact_access_request", "artifact_ownership_offer",
  ]
  static let webOnlyFragments: Set<String> = ["access-requests"]

  static func of(
    _ item: NeedsYouItem, api: AgnesAPI, classify: ((URL) -> ArtifactLink?)? = nil
  ) -> NeedsYouAction {
    if let sessionID = item.chatSessionID { return .conversation(sessionID, requestID: item.chatRequestID) }
    guard let raw = item.url, let url = api.resolve(raw) else {
      return api.resolve(Vocabulary.Path.inbox).map(NeedsYouAction.web) ?? .unavailable
    }
    guard !webOnlyKinds.contains(item.kind),
      let link = classify.map({ $0(url) }) ?? ArtifactLink.classify(url, origin: api.origin),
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

  private(set) var items: [NeedsYouItem] = []
  private(set) var phase: Phase = .loading
  private(set) var count = 0
  private(set) var loadingMore = false
  private(set) var marked: Set<String> = []
  @ObservationIgnored private var marksSeen = false
  @ObservationIgnored private var nextCursor: String?
  @ObservationIgnored private var pagesLoaded = 1
  @ObservationIgnored private var generation = 0
  @ObservationIgnored private var countSerial = 0

  init(knownCount: Int = 0) {
    count = max(0, knownCount)
  }

  func isNew(_ item: NeedsYouItem) -> Bool {
    marked.contains(item.id)
  }

  func mark(_ reading: NeedsYouCountReading, lastSeen: Date?) {
    guard reading.count > 0, reading.reportsBadge, let lastSeen else { return }
    let rows = NeedsYouMarks.rows(items, count: reading.count, lastSeen: lastSeen)
    marked = marksSeen ? marked.union(rows) : rows
    marksSeen = false
  }

  func accept(_ reading: NeedsYouCountReading) {
    count = max(0, reading.count)
    if count == 0, !marksSeen { marked = [] }
  }

  func marksWereSeen() {
    marksSeen = true
  }

  func clearSeenMarks() {
    guard marksSeen else { return }
    marked = []
    marksSeen = false
  }

  var hasMore: Bool { nextCursor != nil }

  func reload(api: any NeedsYouBackend, onUnauthorized: () -> Void) async -> NeedsYouCountReading? {
    generation += 1
    let current = generation
    loadingMore = false
    let last = items.last?.id
    do {
      let page = try await api.needsYou(before: nil, limit: Self.pageSize)
      guard current == generation else { return nil }
      var fresh = page.items
      var next = page.nextCursor
      var pages = 1
      while let cursor = next,
        pages < pagesLoaded
          || (pages == pagesLoaded && last != nil && !fresh.contains { $0.id == last })
      {
        let older = try await api.needsYou(before: cursor, limit: Self.pageSize)
        guard current == generation else { return nil }
        fresh = NeedsYouPage.appending(older.items, to: fresh)
        next = older.nextCursor == cursor ? nil : older.nextCursor
        pages += 1
      }
      items = fresh
      nextCursor = next
      pagesLoaded = pages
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

  func markSeen(api: any NeedsYouBackend, onUnauthorized: () -> Void) async -> Bool {
    do {
      try await api.markNeedsYouSeen()
      return true
    } catch APIError.unauthorized {
      onUnauthorized()
      return false
    } catch {
      return false
    }
  }

  func refreshCount(api: any NeedsYouBackend, onUnauthorized: () -> Void) async -> NeedsYouCountReading? {
    countSerial += 1
    let current = countSerial
    do {
      let reading = try await api.needsYouNewCountReading()
      guard current == countSerial, let reading else { return nil }
      return reading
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
        pagesLoaded += 1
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

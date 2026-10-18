import Foundation

public enum InboxSection: String, CaseIterable, Identifiable, Sendable {
  case needsYou = "needs_you"
  case updates

  public var id: String { rawValue }

  var cliFlag: String {
    switch self {
    case .needsYou: "--needs-you"
    case .updates: "--updates"
    }
  }

  var title: String {
    switch self {
    case .needsYou: Vocabulary.desktopAgentStatusNeedsYou
    case .updates: Vocabulary.inboxUpdates
    }
  }
}

public struct NotificationCounts: Equatable, Sendable {
  public var count: Int
  public var needsYou: Int
  public var needsYouNew: Int
  public var updatesUnread: Int

  public init(count: Int = 0, needsYou: Int = 0, needsYouNew: Int = 0, updatesUnread: Int = 0) {
    self.count = count
    self.needsYou = needsYou
    self.needsYouNew = needsYouNew
    self.updatesUnread = updatesUnread
  }

  static func decode(_ value: JSONValue) -> NotificationCounts {
    NotificationCounts(
      count: value["count"]?.intValue ?? 0,
      needsYou: value["needs_you"]?.intValue ?? 0,
      needsYouNew: value["needs_you_new"]?.intValue ?? 0,
      updatesUnread: value["updates_unread"]?.intValue ?? 0)
  }
}

public struct NotificationItem: Identifiable, Equatable, Sendable {
  public let id: String
  public var kind: String
  public var title: String
  public var body: String?
  public var url: String?
  public var reason: String?
  public var targetType: String?
  public var targetID: String?
  public var createdAt: String?
  public var readAt: String?
  public var resolvedAt: String?
  public var resolution: String?
  public var needsYou: Bool

  public init(
    id: String, kind: String, title: String, body: String? = nil, url: String? = nil,
    reason: String? = nil, targetType: String? = nil, targetID: String? = nil,
    createdAt: String? = nil, readAt: String? = nil, resolvedAt: String? = nil,
    resolution: String? = nil, needsYou: Bool = false
  ) {
    self.id = id
    self.kind = kind
    self.title = title
    self.body = body
    self.url = url
    self.reason = reason
    self.targetType = targetType
    self.targetID = targetID
    self.createdAt = createdAt
    self.readAt = readAt
    self.resolvedAt = resolvedAt
    self.resolution = resolution
    self.needsYou = needsYou
  }

  public var isUnread: Bool { readAt == nil && resolvedAt == nil }
  public var activityAt: String? { resolvedAt ?? createdAt }

  static func decode(_ value: JSONValue) -> NotificationItem? {
    guard let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    func text(_ key: String) -> String? {
      value[key].flatMap { $0.isNull ? nil : $0.stringValue }
    }
    return NotificationItem(
      id: id,
      kind: text("kind") ?? "",
      title: text("title") ?? "",
      body: text("body"),
      url: text("url"),
      reason: text("reason"),
      targetType: text("target_type"),
      targetID: text("target_id"),
      createdAt: text("created_at"),
      readAt: text("read_at"),
      resolvedAt: text("resolved_at"),
      resolution: text("resolution"),
      needsYou: value["needs_you"]?.boolValue ?? false)
  }
}

public struct NotificationPage: Equatable, Sendable {
  public let items: [NotificationItem]
  public let nextCursor: String?

  public init(items: [NotificationItem], nextCursor: String?) {
    self.items = items
    self.nextCursor = nextCursor
  }
}

public struct InboxGroup: Identifiable, Equatable, Sendable {
  public let label: String
  public let items: [NotificationItem]
  public var id: String { label }
}

public enum InboxRoute: Equatable, Sendable {
  case chatSession(String)
  case agentConversation(agentID: String)
  case browser(path: String)
  case none

  static let chatPath = "/chat"

  public static func resolve(_ item: NotificationItem) -> InboxRoute {
    if item.targetType == "chat_session", let id = item.targetID, !id.isEmpty {
      return .chatSession(id)
    }
    guard let url = item.url, isRelativeInstancePath(url) else { return .none }
    if let components = URLComponents(string: url), components.path == chatPath {
      let query = components.queryItems ?? []
      if let session = query.first(where: { $0.name == "session" })?.value, !session.isEmpty {
        return .chatSession(session)
      }
      if let agent = query.first(where: { $0.name == "agent" })?.value, !agent.isEmpty {
        return .agentConversation(agentID: agent)
      }
    }
    return .browser(path: url)
  }

  static func isRelativeInstancePath(_ url: String) -> Bool {
    url.hasPrefix("/") && !url.hasPrefix("//") && !url.contains("\\")
  }
}

public enum InboxKind {
  private static let labels: [String: String] = [
    "admin_queue": Vocabulary.inboxKindAdminQueue,
    "artifact_access_request": Vocabulary.inboxKindAccessRequest,
    "artifact_access_request_declined": Vocabulary.inboxKindAccessRequest,
    "agent_schedule_attention": Vocabulary.inboxKindScheduledAgent,
    "artifact_expiry": Vocabulary.inboxKindExpiry,
    "artifact_code_review": Vocabulary.inboxKindLiveDataReview,
    "artifact_mention": Vocabulary.inboxKindMention,
    "artifact_share": Vocabulary.agentsSharedWithYou,
    "artifact_watch": Vocabulary.inboxKindWatch,
    "store_verification": Vocabulary.inboxKindStore,
    "store_submission": Vocabulary.inboxKindStore,
    "corporate_memory_pending": Vocabulary.inboxKindCorporateMemory,
    "folder_reindex": Vocabulary.inboxKindFolderReindex,
    "sharepoint_crawl_overdue": Vocabulary.inboxKindSharepointCrawl,
    "issue_support_reply": Vocabulary.inboxKindYourReport,
    "agent_share_decision": Vocabulary.inboxKindAgentSharing,
    "agent_share_declined": Vocabulary.inboxKindAgentSharing,
    "agent_share_changed": Vocabulary.inboxKindAgentSharing,
    "agent_shared_with_you": Vocabulary.inboxKindAgentSharing,
    "memory_auto_default": Vocabulary.menuWhatAgnesRemembers,
  ]

  private static let walletPrefixes = ["access.", "purchase.", "wallet.", "allowance.", "merchant."]

  public static func label(for kind: String) -> String {
    if let known = labels[kind] { return known }
    if walletPrefixes.contains(where: { kind.hasPrefix($0) }) { return Vocabulary.inboxKindWallet }
    return Vocabulary.inboxKindFallback
  }

  public static func groups(_ items: [NotificationItem]) -> [InboxGroup] {
    let sorted = items.sorted { lhs, rhs in
      let left = lhs.activityAt ?? ""
      let right = rhs.activityAt ?? ""
      return left == right ? lhs.id < rhs.id : left > right
    }
    var order: [String] = []
    var buckets: [String: [NotificationItem]] = [:]
    for item in sorted {
      let label = label(for: item.kind)
      if buckets[label] == nil { order.append(label) }
      buckets[label, default: []].append(item)
    }
    return order.map { InboxGroup(label: $0, items: buckets[$0] ?? []) }
  }
}

import Foundation

public struct ConversationRow: Identifiable, Equatable, Sendable {
  public let id: String
  public var title: String?
  public var agentID: String?
  public var surface: String?
  public var lastMessageAt: String?
  public var messageCount: Int?
  public var pinned: Bool?
  public var archived: Bool?

  public init(
    id: String,
    title: String? = nil,
    agentID: String? = nil,
    surface: String? = nil,
    lastMessageAt: String? = nil,
    messageCount: Int? = nil,
    pinned: Bool? = nil,
    archived: Bool? = nil
  ) {
    self.id = id
    self.title = title
    self.agentID = agentID
    self.surface = surface
    self.lastMessageAt = lastMessageAt
    self.messageCount = messageCount
    self.pinned = pinned
    self.archived = archived
  }

  public var isResumable: Bool { agentID != nil }

  public func merging(_ other: ConversationRow) -> ConversationRow {
    ConversationRow(
      id: id,
      title: other.title ?? title,
      agentID: other.agentID ?? agentID,
      surface: other.surface ?? surface,
      lastMessageAt: other.lastMessageAt ?? lastMessageAt,
      messageCount: other.messageCount ?? messageCount,
      pinned: other.pinned ?? pinned,
      archived: other.archived ?? archived)
  }

  public var displayTitle: String {
    if let title, !title.isEmpty { return title }
    return "Untitled conversation"
  }
}

public struct AgentRow: Identifiable, Equatable, Sendable {
  public let id: String
  public let slug: String
  public let name: String

  public init(id: String, slug: String, name: String) {
    self.id = id
    self.slug = slug
    self.name = name
  }
}

import Foundation

public struct AgentTopicRow: Identifiable, Equatable, Sendable {
  public let sessionID: String
  public var title: String?
  public var lastMessageAt: String?
  public var agentPostSeq: Int?
  public var readSeq: Int?
  public var unreadFlag: Bool?
  public var createdBy: String?

  public var id: String { sessionID }

  public init(
    sessionID: String, title: String? = nil, lastMessageAt: String? = nil, agentPostSeq: Int? = nil,
    readSeq: Int? = nil, unreadFlag: Bool? = nil, createdBy: String? = nil
  ) {
    self.sessionID = sessionID
    self.title = title
    self.lastMessageAt = lastMessageAt
    self.agentPostSeq = agentPostSeq
    self.readSeq = readSeq
    self.unreadFlag = unreadFlag
    self.createdBy = createdBy
  }

  public var isUnread: Bool {
    if let agentPostSeq, let readSeq { return agentPostSeq > readSeq }
    return unreadFlag ?? false
  }

  public var displayTitle: String {
    if let title, !title.trimmingCharacters(in: .whitespaces).isEmpty { return title }
    return Vocabulary.agentsTopicUntitled
  }

  public static func decode(_ value: JSONValue) -> AgentTopicRow? {
    guard let id = value["session_id"]?.stringValue, !id.isEmpty else { return nil }
    return AgentTopicRow(
      sessionID: id,
      title: value["title"]?.stringValue,
      lastMessageAt: value["last_message_at"]?.stringValue,
      agentPostSeq: value["agent_post_seq"]?.intValue,
      readSeq: value["read_seq"]?.intValue,
      unreadFlag: value["unread"]?.boolValue,
      createdBy: value["created_by"]?.stringValue)
  }
}

public struct AgentConversationRow: Identifiable, Equatable, Sendable {
  public let agentID: String
  public var sessionID: String?
  public var agentSlug: String
  public var agentName: String?
  public var isDefault: Bool
  public var isPersonalAgent: Bool
  public var lastMessageAt: String?
  public var agentPostSeq: Int?
  public var readSeq: Int?
  public var unreadFlag: Bool?
  public var mainUnreadFlag: Bool?
  public var topics: [AgentTopicRow]

  public var id: String { agentID }

  public init(
    agentID: String, sessionID: String?, agentSlug: String, agentName: String? = nil,
    isDefault: Bool = false, isPersonalAgent: Bool = false, lastMessageAt: String? = nil,
    agentPostSeq: Int? = nil, readSeq: Int? = nil, unreadFlag: Bool? = nil,
    mainUnreadFlag: Bool? = nil, topics: [AgentTopicRow] = []
  ) {
    self.agentID = agentID
    self.sessionID = sessionID
    self.agentSlug = agentSlug
    self.agentName = agentName
    self.isDefault = isDefault
    self.isPersonalAgent = isPersonalAgent
    self.lastMessageAt = lastMessageAt
    self.agentPostSeq = agentPostSeq
    self.readSeq = readSeq
    self.unreadFlag = unreadFlag
    self.mainUnreadFlag = mainUnreadFlag
    self.topics = topics
  }

  public var isMainUnread: Bool {
    if let agentPostSeq, let readSeq { return agentPostSeq > readSeq }
    return mainUnreadFlag ?? false
  }

  public var hasUnread: Bool {
    if agentPostSeq == nil || readSeq == nil, mainUnreadFlag == nil, topics.isEmpty {
      return unreadFlag ?? false
    }
    return isMainUnread || topics.contains(where: \.isUnread)
  }

  public var displayName: String {
    if let agentName, !agentName.isEmpty { return agentName }
    return agentSlug
  }

  public func markingRead(sessionID target: String, upTo seq: Int) -> AgentConversationRow {
    var copy = self
    if target == sessionID {
      copy.readSeq = max(readSeq ?? 0, seq)
      if let agentPostSeq, seq >= agentPostSeq { copy.mainUnreadFlag = false }
    }
    copy.topics = topics.map { topic in
      guard topic.sessionID == target else { return topic }
      var updated = topic
      updated.readSeq = max(topic.readSeq ?? 0, seq)
      if let post = topic.agentPostSeq, seq >= post { updated.unreadFlag = false }
      return updated
    }
    copy.unreadFlag = copy.hasUnread
    return copy
  }

  public static func decode(_ value: JSONValue) -> AgentConversationRow? {
    guard let agentID = value["agent_id"]?.stringValue, !agentID.isEmpty,
      let slug = value["agent_slug"]?.stringValue, !slug.isEmpty
    else { return nil }
    return AgentConversationRow(
      agentID: agentID,
      sessionID: value["session_id"]?.stringValue,
      agentSlug: slug,
      agentName: value["agent_name"]?.stringValue,
      isDefault: value["is_default"]?.boolValue ?? false,
      isPersonalAgent: value["is_personal_agent"]?.boolValue ?? false,
      lastMessageAt: value["last_message_at"]?.stringValue,
      agentPostSeq: value["agent_post_seq"]?.intValue,
      readSeq: value["read_seq"]?.intValue,
      unreadFlag: value["unread"]?.boolValue,
      mainUnreadFlag: value["main_unread"]?.boolValue,
      topics: (value["topics"]?.arrayValue ?? []).compactMap(AgentTopicRow.decode))
  }

  public static func ordered(_ rows: [AgentConversationRow]) -> [AgentConversationRow] {
    rows.filter(\.isPersonalAgent) + rows.filter { !$0.isPersonalAgent }
  }
}

public struct AgentThreadRow: Identifiable, Equatable, Sendable {
  public let sessionID: String
  public var isMain: Bool
  public var title: String?
  public var agentSlug: String?
  public var messageCount: Int?
  public var lastMessageAt: String?
  public var unread: Bool
  public var closedAt: String?

  public var id: String { sessionID }
  public var isClosed: Bool { closedAt != nil }

  public var displayTitle: String {
    if isMain { return Vocabulary.agentsTopicMainConversation }
    if let title, !title.trimmingCharacters(in: .whitespaces).isEmpty { return title }
    return Vocabulary.agentsTopicUntitled
  }

  public static func decode(_ value: JSONValue) -> AgentThreadRow? {
    guard let id = value["session_id"]?.stringValue, !id.isEmpty else { return nil }
    let closed = value["closed_at"].flatMap { $0.isNull ? nil : $0.stringValue }
    return AgentThreadRow(
      sessionID: id,
      isMain: value["kind"]?.stringValue == "main",
      title: value["title"]?.stringValue,
      agentSlug: value["agent_slug"]?.stringValue,
      messageCount: value["message_count"]?.intValue,
      lastMessageAt: value["last_message_at"]?.stringValue,
      unread: value["unread"]?.boolValue ?? false,
      closedAt: closed)
  }
}

public struct AgentThreadPage: Equatable, Sendable {
  public let rows: [AgentThreadRow]
  public let nextCursor: String?

  public init(rows: [AgentThreadRow], nextCursor: String?) {
    self.rows = rows
    self.nextCursor = nextCursor
  }
}

public enum AgentThreadTarget: Equatable, Sendable {
  case main(agentSlug: String)
  case topic(topicID: String)
}

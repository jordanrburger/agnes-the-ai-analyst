import AgnesCore
import Foundation

public struct ChannelRailRow: Identifiable, Equatable, Sendable {
  public let id: String
  public var name: String
  public var agentID: String
  public var agentName: String
  public var unread: Int
  public var mentioned: Bool
  public var blocked: Bool
  public var sealed: Bool

  public init(
    id: String, name: String, agentID: String, agentName: String, unread: Int = 0,
    mentioned: Bool = false, blocked: Bool = false, sealed: Bool = false
  ) {
    self.id = id
    self.name = name
    self.agentID = agentID
    self.agentName = agentName
    self.unread = unread
    self.mentioned = mentioned
    self.blocked = blocked
    self.sealed = sealed
  }

  public var isUnread: Bool { unread > 0 || mentioned }

  static func decodeRail(_ value: JSONValue) -> [ChannelRailRow] {
    var rows: [ChannelRailRow] = []
    for group in value["data"]?.arrayValue ?? [] {
      let agentID = group["agent_id"]?.stringValue ?? ""
      let agentName = group["agent_name"]?.stringValue ?? ""
      for channel in group["channels"]?.arrayValue ?? [] {
        guard let id = channel["id"]?.stringValue, !id.isEmpty else { continue }
        rows.append(
          ChannelRailRow(
            id: id, name: channel["name"]?.stringValue ?? "", agentID: agentID,
            agentName: agentName, unread: max(channel["unread"]?.intValue ?? 0, 0),
            mentioned: channel["mentioned"]?.boolValue ?? false,
            blocked: channel["blocked"]?.boolValue ?? false,
            sealed: channel["sealed"]?.boolValue ?? false))
      }
    }
    return rows.sorted {
      let order = $0.name.localizedCaseInsensitiveCompare($1.name)
      return order == .orderedSame ? $0.id < $1.id : order == .orderedAscending
    }
  }
}

public struct ChannelDetail: Equatable, Sendable {
  public let id: String
  public var name: String
  public var agentSlug: String?
  public var agentName: String?
  public var role: String?
  public var status: String?
  public var viewerUserID: String?
  public var canAskAgent: Bool?
  public var askAgentRefusal: String?

  public init(
    id: String, name: String, agentSlug: String? = nil, agentName: String? = nil,
    role: String? = nil, status: String? = nil, viewerUserID: String? = nil,
    canAskAgent: Bool? = nil, askAgentRefusal: String? = nil
  ) {
    self.id = id
    self.name = name
    self.agentSlug = agentSlug
    self.agentName = agentName
    self.role = role
    self.status = status
    self.viewerUserID = viewerUserID
    self.canAskAgent = canAskAgent
    self.askAgentRefusal = askAgentRefusal
  }

  public var isArchived: Bool { status == "archived" }
  public var isManager: Bool { role == "owner" || role == "manager" }
  public var displayAgentName: String { agentName ?? agentSlug ?? "" }

  static func decode(_ value: JSONValue) throws -> ChannelDetail {
    guard let id = value["id"]?.stringValue, !id.isEmpty else {
      throw AgnesCLIError.invalidJSON("channel show: missing id")
    }
    return ChannelDetail(
      id: id, name: value["name"]?.stringValue ?? "", agentSlug: value["agent_slug"]?.stringValue,
      agentName: value["agent_name"]?.stringValue, role: value["role"]?.stringValue,
      status: value["status"]?.stringValue, viewerUserID: value["viewer_user_id"]?.stringValue,
      canAskAgent: value["can_ask_agent"]?.boolValue,
      askAgentRefusal: value["ask_agent_refusal"]?.stringValue)
  }
}

public struct ChannelMember: Identifiable, Equatable, Sendable {
  public let userID: String
  public var email: String?
  public var name: String?
  public var role: String?

  public init(userID: String, email: String? = nil, name: String? = nil, role: String? = nil) {
    self.userID = userID
    self.email = email
    self.name = name
    self.role = role
  }

  public var id: String { userID }

  var emailLocalPart: String? {
    guard let email, let local = email.split(separator: "@", maxSplits: 1).first, !local.isEmpty
    else { return nil }
    return local.lowercased()
  }

  public var displayName: String {
    if let name = name?.trimmingCharacters(in: .whitespacesAndNewlines), !name.isEmpty { return name }
    return emailLocalPart ?? Vocabulary.channelsMemberFallback
  }

  static func decodeList(_ value: JSONValue) -> [ChannelMember] {
    (value["data"]?.arrayValue ?? []).compactMap { row in
      guard let id = row["user_id"]?.stringValue, !id.isEmpty else { return nil }
      return ChannelMember(
        userID: id, email: row["email"]?.stringValue, name: row["name"]?.stringValue,
        role: row["role"]?.stringValue)
    }
  }
}

public enum ChannelTurnStatus: String, Equatable, Sendable {
  case running
  case done
  case failed
  case cancelled
  case refused
  case unknown

  init(raw: String?) {
    self = raw.flatMap(ChannelTurnStatus.init(rawValue:)) ?? .unknown
  }
}

public struct ChannelTurn: Identifiable, Equatable, Sendable {
  public let id: String
  public var status: ChannelTurnStatus
  public var actorUserID: String?
  public var actorName: String?
  public var refusalCode: String?

  public init(
    id: String, status: ChannelTurnStatus, actorUserID: String? = nil, actorName: String? = nil,
    refusalCode: String? = nil
  ) {
    self.id = id
    self.status = status
    self.actorUserID = actorUserID
    self.actorName = actorName
    self.refusalCode = refusalCode
  }

  static func decode(_ value: JSONValue?) -> ChannelTurn? {
    guard let value, let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    return ChannelTurn(
      id: id, status: ChannelTurnStatus(raw: value["status"]?.stringValue),
      actorUserID: value["actor_user_id"]?.stringValue, actorName: value["actor_name"]?.stringValue,
      refusalCode: value["refusal_code"]?.stringValue)
  }
}

public struct ChannelThread: Identifiable, Equatable, Sendable {
  public let id: String
  public var title: String
  public var messageCount: Int
  public var lastMessageAt: String?
  public var closedAt: String?
  public var readSeq: Int
  public var unread: Int
  public var turn: ChannelTurn?

  public init(
    id: String, title: String, messageCount: Int = 0, lastMessageAt: String? = nil,
    closedAt: String? = nil, readSeq: Int = 0, unread: Int = 0, turn: ChannelTurn? = nil
  ) {
    self.id = id
    self.title = title
    self.messageCount = messageCount
    self.lastMessageAt = lastMessageAt
    self.closedAt = closedAt
    self.readSeq = readSeq
    self.unread = unread
    self.turn = turn
  }

  public var isClosed: Bool { closedAt != nil }
  public var isAgentAnswering: Bool { turn?.status == .running }

  static func decode(_ value: JSONValue) -> ChannelThread? {
    guard let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    let closed = value["closed_at"]
    return ChannelThread(
      id: id, title: value["title"]?.stringValue ?? "",
      messageCount: max(value["message_count"]?.intValue ?? 0, 0),
      lastMessageAt: value["last_message_at"]?.stringValue,
      closedAt: closed?.isNull == false ? closed?.stringValue : nil,
      readSeq: max(value["read_seq"]?.intValue ?? 0, 0), unread: max(value["unread"]?.intValue ?? 0, 0),
      turn: ChannelTurn.decode(value["turn"]))
  }

  static func decodeList(_ value: JSONValue) -> [ChannelThread] {
    (value["data"]?.arrayValue ?? []).compactMap(decode)
  }
}

public enum ChannelAuthorKind: String, Equatable, Sendable {
  case person
  case agent
  case system
}

public struct ChannelMessage: Identifiable, Equatable, Sendable {
  public let seq: Int
  public var messageID: String
  public var authorKind: ChannelAuthorKind
  public var authorUserID: String?
  public var authorName: String?
  public var body: String
  public var turnID: String?
  public var createdAt: String?

  public var id: Int { seq }

  public init(
    seq: Int, messageID: String = "", authorKind: ChannelAuthorKind, authorUserID: String? = nil,
    authorName: String? = nil, body: String, turnID: String? = nil, createdAt: String? = nil
  ) {
    self.seq = seq
    self.messageID = messageID
    self.authorKind = authorKind
    self.authorUserID = authorUserID
    self.authorName = authorName
    self.body = body
    self.turnID = turnID
    self.createdAt = createdAt
  }

  static func decode(_ value: JSONValue?) -> ChannelMessage? {
    guard let value, let seq = value["seq"]?.intValue, seq > 0 else { return nil }
    return ChannelMessage(
      seq: seq, messageID: value["id"]?.stringValue ?? "",
      authorKind: ChannelAuthorKind(rawValue: value["author_kind"]?.stringValue ?? "") ?? .system,
      authorUserID: value["author_user_id"]?.stringValue,
      authorName: value["author_name"]?.stringValue, body: value["body"]?.stringValue ?? "",
      turnID: value["turn_id"]?.stringValue, createdAt: value["created_at"]?.stringValue)
  }
}

public struct ChannelMessagePage: Equatable, Sendable {
  public var messages: [ChannelMessage]
  public var hasMore: Bool
  public var lastSeq: Int
  public var readSeq: Int
  public var threadClosed: Bool
  public var turn: ChannelTurn?

  public init(
    messages: [ChannelMessage], hasMore: Bool = false, lastSeq: Int = 0, readSeq: Int = 0,
    threadClosed: Bool = false, turn: ChannelTurn? = nil
  ) {
    self.messages = messages
    self.hasMore = hasMore
    self.lastSeq = lastSeq
    self.readSeq = readSeq
    self.threadClosed = threadClosed
    self.turn = turn
  }

  static func decode(_ value: JSONValue) -> ChannelMessagePage {
    ChannelMessagePage(
      messages: (value["data"]?.arrayValue ?? []).compactMap(ChannelMessage.decode),
      hasMore: value["has_more"]?.boolValue ?? false, lastSeq: value["last_seq"]?.intValue ?? 0,
      readSeq: value["read_seq"]?.intValue ?? 0,
      threadClosed: value["thread_closed"]?.boolValue ?? false,
      turn: ChannelTurn.decode(value["turn"]))
  }
}

public struct ChannelPostResult: Equatable, Sendable {
  public var message: ChannelMessage?
  public var turn: ChannelTurn?

  static func decode(_ value: JSONValue) -> ChannelPostResult {
    ChannelPostResult(
      message: ChannelMessage.decode(value["message"]), turn: ChannelTurn.decode(value["turn"]))
  }
}

public struct ChannelPostRefusal: Error, Equatable, Sendable {
  public let code: String
  public let stored: ChannelMessage

  static func decode(_ text: String) -> ChannelPostRefusal? {
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard trimmed.hasPrefix("{"),
      let value = try? JSONDecoder().decode(JSONValue.self, from: Data(trimmed.utf8)),
      let code = value["error"]?.stringValue,
      let stored = ChannelMessage.decode(value["message"])
    else { return nil }
    return ChannelPostRefusal(code: code, stored: stored)
  }
}

public struct ChannelReadResult: Equatable, Sendable {
  public var readSeq: Int
  public var unread: Int

  static func decode(_ value: JSONValue) -> ChannelReadResult {
    ChannelReadResult(
      readSeq: value["read_seq"]?.intValue ?? 0, unread: max(value["unread"]?.intValue ?? 0, 0))
  }
}

public enum ChannelComposer {
  public static func mentionsAgent(_ text: String, agentSlug: String?) -> Bool {
    guard let agentSlug, !agentSlug.isEmpty else { return false }
    let escaped = NSRegularExpression.escapedPattern(for: "@" + agentSlug)
    let pattern = "(?<![\\w@.])" + escaped + "(?![\\w@\u{FF20}+-]|\\.\\w|'\\w)"
    guard let regex = try? NSRegularExpression(pattern: pattern, options: [.caseInsensitive])
    else { return false }
    return regex.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)) != nil
  }

  public static func asksAgent(text: String, agentSlug: String?, askToggle: Bool) -> Bool {
    askToggle || mentionsAgent(text, agentSlug: agentSlug)
  }
}

public enum ChannelReadAck {
  public static func target(displayedSeqs: [Int], readSeq: Int, seenThrough: Int) -> Int? {
    guard let first = displayedSeqs.min(), seenThrough > 0 else { return nil }
    guard first <= readSeq + 1 else { return nil }
    let present = Set(displayedSeqs)
    var contiguous = first
    while present.contains(contiguous + 1) { contiguous += 1 }
    let target = min(contiguous, seenThrough)
    return target > readSeq ? target : nil
  }
}

public enum ChannelTurnOutcome: Equatable, Sendable {
  case failed(turnID: String, code: String?)
  case cancelled(turnID: String, code: String?)
  case refused(turnID: String, code: String?)
  case lost(turnID: String)

  public var turnID: String {
    switch self {
    case .failed(let id, _), .cancelled(let id, _), .refused(let id, _), .lost(let id): id
    }
  }

  static func ended(_ turn: ChannelTurn) -> ChannelTurnOutcome? {
    switch turn.status {
    case .running, .done: nil
    case .failed, .unknown: .failed(turnID: turn.id, code: turn.refusalCode)
    case .cancelled: .cancelled(turnID: turn.id, code: turn.refusalCode)
    case .refused: .refused(turnID: turn.id, code: turn.refusalCode)
    }
  }
}

public enum ChannelText {
  public static let lockingCodes: Set<String> = [
    "channel_not_found", "thread_not_found", "not_a_member", "channel_scope_not_shared",
    "channel_sealed", "chat_access_denied", "chat_channels_disabled",
  ]

  public static func reason(_ code: String?) -> String {
    knownReason(code) ?? Vocabulary.channelsReasonGeneric
  }

  public static func knownReason(_ code: String?) -> String? {
    switch code {
    case "channel_not_found": Vocabulary.channelsReasonChannelNotFound
    case "thread_not_found": Vocabulary.channelsReasonThreadNotFound
    case "not_a_member": Vocabulary.channelsReasonNotAMember
    case "channel_scope_not_shared": Vocabulary.channelsReasonScopeNotShared
    case "channel_sealed": Vocabulary.channelsReasonSealed
    case "chat_access_denied": Vocabulary.channelsReasonChatAccessDenied
    case "chat_channels_disabled": Vocabulary.channelsReasonDisabled
    case "channel_archived": Vocabulary.channelsReasonArchived
    case "channel_agent_unavailable": Vocabulary.channelsReasonAgentUnavailable
    case "agent_not_allowed_in_channels": Vocabulary.channelsReasonAgentNotAllowed
    case "mention_requires_agent_access": Vocabulary.channelsReasonMentionRequiresAccess
    case "turn_running": Vocabulary.channelsReasonTurnRunning
    case "thread_limit_reached": Vocabulary.channelsReasonThreadLimit
    case "channel_thread_busy": Vocabulary.channelsReasonThreadBusy
    case "concurrency_cap": Vocabulary.channelsReasonConcurrencyCap
    case "chat_disabled": Vocabulary.channelsReasonChatDisabled
    case "thread_closed": Vocabulary.channelsTopicDonePlaceholder
    case "message_too_long": Vocabulary.channelsReasonMessageTooLong
    default: nil
    }
  }

  static func cause(_ code: String?) -> String? {
    switch code {
    case "channel_scope_not_shared": Vocabulary.channelsCauseScopeNotShared
    case "channel_sealed": Vocabulary.channelsCauseSealed
    case "lease_expired": Vocabulary.channelsCauseLeaseExpired
    case "stopped": Vocabulary.channelsCauseStopped
    case "member_removed": Vocabulary.channelsCauseMemberRemoved
    case "agent_not_allowed_in_channels": Vocabulary.channelsCauseAgentNotAllowed
    case "channel_archived": Vocabulary.channelsCauseArchived
    case "context_epoch_changed": Vocabulary.channelsCauseContextChanged
    case "channel_agent_unavailable": Vocabulary.channelsCauseAgentUnavailable
    default: nil
    }
  }

  static func note(lead: String, code: String?) -> String {
    guard let why = cause(code) else { return Vocabulary.channelsNoteLead(lead: lead) }
    return Vocabulary.channelsNoteWithCause(lead: lead, why: why)
  }

  public static func systemNote(_ body: String) -> String {
    let parts = body.split(separator: ":", maxSplits: 1).map(String.init)
    let kind = parts.first ?? ""
    let code = parts.count > 1 ? parts[1] : nil
    switch kind {
    case "answer_withheld": return note(lead: Vocabulary.channelsNoteWithheld, code: code)
    case "turn_failed": return note(lead: Vocabulary.channelsNoteFailed, code: code)
    case "turn_cancelled": return note(lead: Vocabulary.channelsNoteCancelled, code: code)
    case "turn_refused": return note(lead: Vocabulary.channelsNoteRefused, code: code)
    default: return Vocabulary.channelsNoteNotPublished
    }
  }

  public static func outcome(_ outcome: ChannelTurnOutcome) -> String {
    switch outcome {
    case .failed(_, let code): note(lead: Vocabulary.channelsNoteFailed, code: code)
    case .cancelled(_, let code): note(lead: Vocabulary.channelsNoteCancelled, code: code)
    case .refused(_, let code): note(lead: Vocabulary.channelsNoteRefused, code: code)
    case .lost: Vocabulary.channelsTurnStatusLost
    }
  }
}

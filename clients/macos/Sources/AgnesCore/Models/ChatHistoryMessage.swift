import Foundation

public struct ChatHistoryMessage: Equatable, Sendable, Identifiable {
  public let id: String
  public let role: String
  public let content: String
  public let toolCalls: JSONValue?
  public let createdAt: String?
  public let contentTruncated: Bool

  public init(
    id: String,
    role: String,
    content: String,
    toolCalls: JSONValue?,
    createdAt: String?,
    contentTruncated: Bool
  ) {
    self.id = id
    self.role = role
    self.content = content
    self.toolCalls = toolCalls
    self.createdAt = createdAt
    self.contentTruncated = contentTruncated
  }
}

extension TranscriptItem {
  public init(historyMessage message: ChatHistoryMessage) {
    let parsed =
      message.role == "assistant"
      ? NextActionsTrailer.parse(message.content)
      : NextActionsTrailer.Result(text: message.content, actions: [])
    let kind: Kind
    var raw: JSONValue?
    switch message.role {
    case "user": kind = .user
    case "assistant": kind = .agent
    default:
      kind = .note
      raw = .object([
        "id": .string(message.id),
        "role": .string(message.role),
        "content": .string(message.content),
        "tool_calls": message.toolCalls ?? .null,
        "created_at": message.createdAt.map(JSONValue.string) ?? .null,
      ])
    }
    self.init(
      id: message.id,
      kind: kind,
      role: message.role,
      text: parsed.text,
      actions: parsed.actions,
      isOpen: false,
      isPersisted: true,
      contentTruncated: message.contentTruncated,
      raw: raw,
      createdAt: message.createdAt
    )
  }
}

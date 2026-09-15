import Foundation

public struct ChatSuggestionSource: Decodable, Equatable, Sendable {
  public let kind: String
  public let id: String
}

public struct ChatSuggestionAction: Decodable, Equatable, Sendable {
  /// `prompt` today; the enum exists server-side so a future "open Library"
  /// suggestion does not change the shape. An unknown kind is not offered.
  public let kind: String
  public let text: String?

  public init(kind: String, text: String?) {
    self.kind = kind
    self.text = text
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    kind = c.value(.kind, default: "")
    text = try? c.decodeIfPresent(String.self, forKey: .text)
  }

  enum CodingKeys: String, CodingKey { case kind, text }

  public static let empty = ChatSuggestionAction(kind: "", text: nil)
}

public struct ChatSuggestion: Decodable, Equatable, Sendable, Identifiable {
  public let id: String
  public let label: String
  public let icon: String?
  public let action: ChatSuggestionAction
  public let sources: [ChatSuggestionSource]

  /// Only a `prompt` suggestion with text can be sent by this version.
  public var promptText: String? {
    guard action.kind == "prompt", let text = action.text, !text.isEmpty else { return nil }
    return text
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = c.value(.id, default: "")
    label = c.value(.label, default: "")
    icon = try? c.decodeIfPresent(String.self, forKey: .icon)
    action = c.value(.action, default: .empty)
    sources = c.value(.sources, default: [])
  }

  enum CodingKeys: String, CodingKey { case id, label, icon, action, sources }
}

struct ChatSuggestionEnvelope: Decodable {
  let items: [ChatSuggestion]
}

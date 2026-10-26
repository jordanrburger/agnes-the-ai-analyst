import AgnesCore
import Foundation

public struct ChatSuggestionSource: Decodable, Equatable, Sendable {
  public let kind: String
  public let id: String
  public let label: String?

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    kind = c.value(.kind, default: "")
    id = c.value(.id, default: "")
    let named = (try? c.decodeIfPresent(String.self, forKey: .label))
      ?? (try? c.decodeIfPresent(String.self, forKey: .name))
    label = named.flatMap { $0.isEmpty ? nil : $0 }
  }

  enum CodingKeys: String, CodingKey { case kind, id, label, name }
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
  /// `app/chat/suggestions.py` emits a `description` per item; the web
  /// renders it into the chip's `aria-label` (`chat_dashboard.js:144-152`,
  /// verified read-only) — this used to be dropped, so the desktop chips
  /// carried no assistive detail line.
  public let description: String?

  public var provenance: String? {
    guard let source = sources.first?.label, !label.contains(source) else { return nil }
    return Vocabulary.chatSuggestionFrom(source: source)
  }

  /// Only a `prompt` suggestion with text can be sent by this version.
  public var promptText: String? {
    guard action.kind == "prompt", let text = action.text, !text.isEmpty else { return nil }
    return text
  }

  /// The chip's accessible name — `"<label> — <description>"`, verbatim
  /// `chat_dashboard.js`'s own `_renderActionCard` (`aria-label` built from
  /// `item.label` as `title` and `item.description || ""` as `reason`,
  /// joined `"${title} — ${reason}"` unconditionally — every suggestion
  /// item is always `available`, so this build never takes that branch's
  /// alternate wording).
  public var accessibilityValue: String {
    "\(label) — \(description ?? "")"
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = try c.requiredID(.id)
    label = c.value(.label, default: "")
    icon = try? c.decodeIfPresent(String.self, forKey: .icon)
    action = c.value(.action, default: .empty)
    sources = c.value(.sources, default: [])
    description = try? c.decodeIfPresent(String.self, forKey: .description)
  }

  enum CodingKeys: String, CodingKey { case id, label, icon, action, sources, description }
}

struct ChatSuggestionEnvelope: Decodable {
  let items: [ChatSuggestion]
}

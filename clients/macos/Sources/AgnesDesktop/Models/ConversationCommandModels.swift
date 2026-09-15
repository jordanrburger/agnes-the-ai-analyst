import Foundation

/// Fix round 1, Important 1: `String`-backed, decoded through `rawValue` —
/// not `Decodable` directly — so an unrecognised group never gets coerced
/// into a known one. See `ConversationFile.groupRaw`/`.group`/`.groupLabel`.
public enum ConversationFileGroup: String, Equatable, Sendable {
  case uploaded
  case generated
}

public struct ConversationFile: Decodable, Equatable, Sendable, Identifiable {
  public let id: String
  public let name: String
  /// The wire value verbatim.
  public let groupRaw: String
  public let sizeBytes: Int?
  public let createdAt: String?

  /// `nil` when `groupRaw` is not one of the cases this build knows — render
  /// `groupLabel` in that case rather than defaulting to `.uploaded`.
  public var group: ConversationFileGroup? { ConversationFileGroup(rawValue: groupRaw) }

  /// Always safe to display, whether or not this build recognises the
  /// group as a typed `ConversationFileGroup`.
  public var groupLabel: String { groupRaw }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = c.value(.id, default: "")
    name = c.value(.name, default: "")
    groupRaw = c.value(.group, default: "uploaded")
    sizeBytes = try? c.decodeIfPresent(Int.self, forKey: .sizeBytes)
    createdAt = try? c.decodeIfPresent(String.self, forKey: .createdAt)
  }

  enum CodingKeys: String, CodingKey { case id, name, group, sizeBytes, createdAt }
}

struct ConversationFileEnvelope: Decodable {
  let items: [ConversationFile]
}

public struct ChatTranscriptMessage: Decodable, Equatable, Sendable, Identifiable {
  public let id: String
  public let role: String
  public let content: String
  public let createdAt: String?

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = c.value(.id, default: "")
    role = c.value(.role, default: "")
    content = c.value(.content, default: "")
    createdAt = try? c.decodeIfPresent(String.self, forKey: .createdAt)
  }

  enum CodingKeys: String, CodingKey { case id, role, content, createdAt }
}

struct ChatTranscriptEnvelope: Decodable {
  let messages: [ChatTranscriptMessage]
}

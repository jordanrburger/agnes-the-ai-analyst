import Foundation

public enum ConversationFileGroup: String, Decodable, Equatable, Sendable {
  case uploaded
  case generated
}

public struct ConversationFile: Decodable, Equatable, Sendable, Identifiable {
  public let id: String
  public let name: String
  public let group: ConversationFileGroup
  public let sizeBytes: Int?
  public let createdAt: String?

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = c.value(.id, default: "")
    name = c.value(.name, default: "")
    group = (try? c.decodeIfPresent(ConversationFileGroup.self, forKey: .group)).flatMap { $0 }
      ?? .uploaded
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

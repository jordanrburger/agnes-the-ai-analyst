import Foundation

public struct TranscriptItem: Identifiable, Equatable, Sendable {
  public enum Kind: Equatable, Sendable {
    case user
    case agent
    case activity
    case note
    case card
  }

  public let id: String
  public var kind: Kind
  public var role: String
  public var text: String
  public var actions: [String] = []
  public var isOpen: Bool = false
  public var isPersisted: Bool = false
  public var isUnconfirmed: Bool = false
  public var contentTruncated: Bool = false
  public var tags: [String] = []
  public var raw: JSONValue?
  public var revision: Int = 0
  public var byteCount: Int = 0
  public var createdAt: String? = nil
  public var card: InteractiveCard? = nil

  public init(
    id: String,
    kind: Kind,
    role: String,
    text: String,
    actions: [String] = [],
    isOpen: Bool = false,
    isPersisted: Bool = false,
    isUnconfirmed: Bool = false,
    contentTruncated: Bool = false,
    tags: [String] = [],
    raw: JSONValue? = nil,
    revision: Int = 0,
    byteCount: Int = 0,
    createdAt: String? = nil,
    card: InteractiveCard? = nil
  ) {
    self.id = id
    self.kind = kind
    self.role = role
    self.text = text
    self.actions = actions
    self.isOpen = isOpen
    self.isPersisted = isPersisted
    self.isUnconfirmed = isUnconfirmed
    self.contentTruncated = contentTruncated
    self.tags = tags
    self.raw = raw
    self.revision = revision
    self.byteCount = byteCount
    self.createdAt = createdAt
    self.card = card
  }
}

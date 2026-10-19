import Foundation

/// One rendered row of a conversation.
public struct TranscriptItem: Identifiable, Equatable, Sendable {
  public enum Kind: Equatable, Sendable {
    case user
    case agent
    case activity
    /// A history message with a role this client does not render as a bubble,
    /// kept as an inspectable entry rather than dropped.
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
  /// A local item that never received a server id — kept after the persisted
  /// ones on resume, never deduplicated by text.
  public var isUnconfirmed: Bool = false
  public var contentTruncated: Bool = false
  public var tags: [String] = []
  /// The raw payload, stored as-received. Never pretty-printed here — a view
  /// that wants to show it formats lazily, off the main actor, when the item
  /// is actually expanded.
  public var raw: JSONValue?
  /// Bumped on every text change; the Markdown cache keys on (id, revision).
  public var revision: Int = 0
  /// `text.utf8.count`, maintained wherever an open item's `text` changes
  /// (`ChatModel.flushDeltas`) rather than recomputed by a view on every body
  /// evaluation. Only meaningful while `isOpen` — a closed item is never
  /// render-policy-gated on size, so a stale value there is harmless.
  public var byteCount: Int = 0
  /// The server's own timestamp for a persisted history message (Task 7's
  /// per-message actions row); `nil` for a live-appended item the protocol
  /// carries no timestamp for.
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

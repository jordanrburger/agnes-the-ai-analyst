import Foundation

/// One row of `agnes chat sessions --json`.
public struct ConversationRow: Identifiable, Equatable, Sendable {
  public let id: String
  public var title: String?
  public var agentID: String?
  public var surface: String?
  public var lastMessageAt: String?
  /// `nil` when the listing row did not carry this field — never coerced to
  /// `0`/`false`, which would read as a real, known value (Task 6 Finding 10).
  public var messageCount: Int?
  public var pinned: Bool?
  /// `nil` when the listing row did not carry this field — same convention
  /// as `pinned`.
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

  /// A web conversation without an agent cannot be resumed through `--jsonl`.
  public var isResumable: Bool { agentID != nil }

  /// `chat sessions pin|unpin|rename|archive|unarchive --json` return only
  /// the fields the real route actually changed (e.g. `{"id","pinned"}` —
  /// verified read-only against `pd-desktop-web-ia-parity`'s
  /// `app/api/chat.py`), never the whole row. Splicing that minimal answer
  /// into `ChatModel.conversations` by wholesale REPLACING the existing
  /// entry would blank every field the mutation's own route does not return
  /// — a rename's `{id,title}` would silently drop `pinned`, unpinning a
  /// row's visible rail placement as a side effect of renaming it. This
  /// keeps every field `other` did not carry, applying only the ones it
  /// did.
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

/// One row of `agnes agent list --json`.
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

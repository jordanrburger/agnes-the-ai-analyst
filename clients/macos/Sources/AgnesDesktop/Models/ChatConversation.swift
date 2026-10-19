import Foundation

/// `agnes chat sessions`'s listing scope (spec 5.3).
public enum ChatSessionScope: String, Equatable, Sendable {
  /// No `--archived`/`--all` flag: the server's default (non-archived) rows.
  case active
  case archived
  case all
}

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
}

public enum TurnState: Equatable, Sendable {
  case idle
  case starting(opID: String)
  case running(opID: String)

  public var opID: String? {
    switch self {
    case .idle: nil
    case .starting(let opID), .running(let opID): opID
    }
  }

  public var isActive: Bool { opID != nil }
}

public struct PendingCancel: Equatable, Sendable {
  public let opID: String
  public let target: String
}

/// Commands whose result has not arrived. Tracked separately from the turn:
/// `TURN_END` alone cannot re-enable Send while a cancel is still unresolved.
public struct PendingCommands: Equatable, Sendable {
  public var cancel: PendingCancel?
  public var upload: String?
  public var history: String?
  public var earlier: String?
  public var watermark: String?
  public var cardOps: [String: String] = [:]

  public var isIdle: Bool { cancel == nil && upload == nil && history == nil }
}

/// Everything about one conversation that survives its CLI process.
public struct ConversationState: Equatable {
  public var items: [TranscriptItem] = []
  public var draft: String = ""
  public var attachments: [ChatAttachment] = []
  /// Set on an uncertain `TURN_END`, on detach with a turn running,
  /// and on process death with a turn in flight. Never cleared by a history
  /// refresh or by a best-effort cancel.
  public var executionMayContinue = false
  public var uncertainOpID: String?
  public var lastFatal: String?
  public var lastDisconnection: String?
  public var stderrTail: String = ""
  public var retainedBytes: Int = 0
  /// The conversation-level cap marker (`SESSION.history_truncated`).
  public var historyTruncated = false
  public var isReadOnly = false
  public var agentPostSeq: Int?
  public var earlierCursor: String?
  public var hasLoadedEarlier = false

  public init() {}
}

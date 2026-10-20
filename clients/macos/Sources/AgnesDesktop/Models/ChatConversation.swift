import AgnesCore
import Foundation

/// `agnes chat sessions`'s listing scope (spec 5.3).
public enum ChatSessionScope: String, Equatable, Sendable {
  /// No `--archived`/`--all` flag: the server's default (non-archived) rows.
  case active
  case archived
  case all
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

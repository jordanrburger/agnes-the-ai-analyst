import Foundation

/// Fix round 1, Important 1: `String`-backed, decoded through `rawValue` —
/// not `Decodable` directly — so an unrecognised group never gets coerced
/// into a known one. See `ConversationFile.groupRaw`/`.group`/`.groupLabel`.
///
/// Deferred wave, section A, D1: the real
/// `chat sessions files --json` (`GET /api/chat/sessions/{id}/files`,
/// `app/api/chat_session_files.py:345-357`'s `SessionFileEntry`, verified
/// read-only on `pd-desktop-web-ia-parity`) carries no `group` field at
/// all — every file is `{"path", "name", "size_bytes", "modified_at"}`, and
/// the web's own Files drawer (`app/web/templates/chat.html:120`) is a flat
/// list, not split into uploaded/generated sections. `groupRaw` is kept,
/// still tolerant of an optional `group` key (a server that starts sending
/// one degrades gracefully, per this file's usual unknown-value discipline)
/// but defaults to `"uploaded"` when the field is absent, which is every
/// real response today.
public enum ConversationFileGroup: String, Equatable, Sendable {
  case uploaded
  case generated
}

public struct ConversationFile: Decodable, Equatable, Sendable, Identifiable {
  /// The file's own identity: its workspace-relative `path`
  /// (`SessionFileEntry.path`) — the real wire has no separate `id` field,
  /// and `path` is also what `chat sessions files download` takes as its
  /// `file_id` argument (`cli/commands/chat.py:1154-1156`).
  public let id: String
  public let path: String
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
    path = try c.requiredID(.path)
    id = path
    name = c.value(.name, default: "")
    groupRaw = c.value(.group, default: "uploaded")
    sizeBytes = try? c.decodeIfPresent(Int.self, forKey: .sizeBytes)
    createdAt = try? c.decodeIfPresent(String.self, forKey: .modifiedAt)
  }

  enum CodingKeys: String, CodingKey { case path, name, group, sizeBytes, modifiedAt }
}

/// `chat sessions files --json`'s real, flat envelope
/// (`SessionFilesResponse`): `{"files": [...], "truncated", "source",
/// "supported"}` — never `{"items": [...]}`.
///
/// Final review, M5: `truncated` is real (the CLI's own human renderer
/// prints "listing truncated — not every file is shown" for it,
/// `cli/commands/chat.py`) but used to be silently dropped, so a truncated
/// Files drawer read as complete. Decoded here; see `ConversationFilesPage`
/// for the caller-facing shape that carries it.
struct ConversationFileEnvelope: Decodable {
  let files: [ConversationFile]
  let truncated: Bool

  init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    files = c.value(.files, default: [])
    truncated = c.value(.truncated, default: false)
  }

  enum CodingKeys: String, CodingKey { case files, truncated }
}

/// Final review, M5: `chat sessions files`'s files plus whether the
/// listing was truncated server-side — `conversationFiles(executable:
/// conversationID:)` stays the plain `[ConversationFile]` convenience for
/// callers that never needed the flag; `ChatModel.refreshFiles` uses this
/// instead so the Files drawer can say so.
public struct ConversationFilesPage: Equatable, Sendable {
  public let files: [ConversationFile]
  public let truncated: Bool
}

public struct ChatTranscriptMessage: Decodable, Equatable, Sendable, Identifiable {
  public let id: String
  public let role: String
  public let content: String
  public let createdAt: String?

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = try c.requiredID(.id)
    role = c.value(.role, default: "")
    content = c.value(.content, default: "")
    createdAt = try? c.decodeIfPresent(String.self, forKey: .createdAt)
  }

  enum CodingKeys: String, CodingKey { case id, role, content, createdAt }
}

struct ChatTranscriptEnvelope: Decodable {
  let messages: [ChatTranscriptMessage]
}

/// Deferred wave, B3: `chat sessions --json`'s rows plus whatever
/// `next_cursor` the server sent — `AgnesCLIOutputParser.parseChatSessions`
/// stays the bare-`[ConversationRow]` convenience for existing callers that
/// never needed to page (the rail merge, the dashboard); a caller that
/// needs to page (`ChatsBrowseModel`'s "Load more") calls
/// `parseChatSessionsPage` instead.
public struct ConversationPage: Equatable, Sendable {
  public let rows: [ConversationRow]
  public let nextCursor: String?

  public init(rows: [ConversationRow], nextCursor: String?) {
    self.rows = rows
    self.nextCursor = nextCursor
  }
}

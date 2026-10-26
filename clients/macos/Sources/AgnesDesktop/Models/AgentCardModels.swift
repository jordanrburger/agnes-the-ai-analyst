import AgnesCore
import Foundation

/// Kept as a `String`-backed enum decoded through `rawValue`, never
/// `Decodable` directly — a server status this build does not know must
/// never be coerced into a known case (that would render a newer status,
/// e.g. a future `paused`, as a confident but wrong `draft`). See
/// `AgentCard.statusRaw`/`.status`/`.statusLabel`.
public enum AgentStatus: String, Equatable, Sendable {
  case ready
  case draft
}

public struct AgentCounts: Decodable, Equatable, Sendable {
  public let knowledge: Int
  public let tools: Int
  public let surfaces: Int

  public init(knowledge: Int, tools: Int, surfaces: Int) {
    self.knowledge = knowledge
    self.tools = tools
    self.surfaces = surfaces
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    knowledge = c.value(.knowledge, default: 0)
    tools = c.value(.tools, default: 0)
    surfaces = c.value(.surfaces, default: 0)
  }

  enum CodingKeys: String, CodingKey { case knowledge, tools, surfaces }

  public static let empty = AgentCounts(knowledge: 0, tools: 0, surfaces: 0)
}

public struct AgentOwnership: Decodable, Equatable, Sendable {
  /// `mine` | `shared` | `default`; kept as a String so an unknown value
  /// degrades to "no trailing control" rather than failing the whole list.
  /// A missing/unrecognised `kind` must NOT be guessed as `"mine"` — that
  /// would hand a card it does not actually own Manage/Delete controls.
  /// `unknownKind` (empty string, never a real wire value) is the sentinel
  /// both a missing field and a missing `ownership` object (`.empty`)
  /// decode to; every switch on `kind` treats it the same as any other
  /// value it does not recognise — no trailing control.
  public let kind: String
  public let ownerName: String?

  /// Sentinel for "the server did not say" — never a real wire value.
  public static let unknownKind = ""

  public init(kind: String, ownerName: String?) {
    self.kind = kind
    self.ownerName = ownerName
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    kind = c.value(.kind, default: AgentOwnership.unknownKind)
    ownerName = try? c.decodeIfPresent(String.self, forKey: .ownerName)
  }

  enum CodingKeys: String, CodingKey { case kind, ownerName }

  public static let empty = AgentOwnership(kind: AgentOwnership.unknownKind, ownerName: nil)
}

public struct AgentManagementAction: Decodable, Equatable, Sendable {
  public let available: Bool
  public let location: String?
  public let reason: String?
  public let path: String?

  public init(available: Bool, location: String?, reason: String?, path: String?) {
    self.available = available
    self.location = location
    self.reason = reason
    self.path = path
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    available = c.value(.available, default: false)
    location = try? c.decodeIfPresent(String.self, forKey: .location)
    reason = try? c.decodeIfPresent(String.self, forKey: .reason)
    path = try? c.decodeIfPresent(String.self, forKey: .path)
  }

  /// The desktop never mutates an agent in v1: a browser-located action is
  /// the only one it offers, and only when the server gave it a path.
  public var opensInBrowser: Bool { location == "browser" && path != nil }

  enum CodingKeys: String, CodingKey { case available, location, reason, path }

  public static let none = AgentManagementAction(available: false, location: nil, reason: nil, path: nil)
}

public struct AgentManagement: Decodable, Equatable, Sendable {
  public let edit: AgentManagementAction
  public let delete: AgentManagementAction

  public init(edit: AgentManagementAction, delete: AgentManagementAction) {
    self.edit = edit
    self.delete = delete
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    edit = c.value(.edit, default: .none)
    delete = c.value(.delete, default: .none)
  }

  enum CodingKeys: String, CodingKey { case edit, delete }

  public static let empty = AgentManagement(edit: .none, delete: .none)
}

/// One card on the Agents page. Distinct from `AgentRow` (the chat picker's
/// minimal row), which stays as it is.
public struct AgentCard: Decodable, Equatable, Sendable, Identifiable {
  public let id: String
  public let slug: String?
  public let name: String?
  /// The wire value verbatim, decoded as plain text so an unrecognised
  /// status round-trips instead of being lost.
  public let statusRaw: String
  public let role: String?
  public let counts: AgentCounts
  public let ownership: AgentOwnership
  public let management: AgentManagement
  public let initials: String?

  /// `nil` when `statusRaw` is not one of the cases this build knows —
  /// render `statusLabel` in that case rather than falling back to a known
  /// case.
  public var status: AgentStatus? { AgentStatus(rawValue: statusRaw) }

  /// Always safe to display: the raw wire text, whether or not this build
  /// recognises it as a typed `AgentStatus`.
  public var statusLabel: String { statusRaw }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    let card = try? c.nestedContainer(keyedBy: CodingKeys.self, forKey: .card)
    func cardFirst<T: Decodable>(_ key: CodingKeys, _ fallback: T) -> T {
      if let card, let value = try? card.decodeIfPresent(T.self, forKey: key) { return value }
      return c.value(key, default: fallback)
    }
    id = try c.requiredID(.id)
    slug = try? c.decodeIfPresent(String.self, forKey: .slug)
    name = try? c.decodeIfPresent(String.self, forKey: .name)
    statusRaw = cardFirst(.status, "draft")
    role = cardFirst(.role, String?.none)
    counts = cardFirst(.counts, AgentCounts.empty)
    ownership = cardFirst(.ownership, AgentOwnership.empty)
    management = cardFirst(.management, AgentManagement.empty)
    initials = (try? c.decodeIfPresent(String.self, forKey: .initials)).flatMap {
      $0.isEmpty ? nil : $0
    }
  }

  /// Chat is offered only when the agent has a usable slug (spec 3.4).
  public var canChat: Bool {
    guard let slug, !slug.isEmpty else { return false }
    return true
  }

  enum CodingKeys: String, CodingKey {
    case id, slug, name, status, role, counts, ownership, management, initials, card
  }
}

/// `agent list --json` prints a BARE array (`cli/commands/agent.py:188-196`,
/// verified on `pd-desktop-web-ia-parity`, read-only: `rows =
/// resp.json().get("data", [])` then `json.dumps(rows)` — the CLI already
/// unwraps `data`). This envelope decodes either that bare array OR a
/// `{"data": [...]}` object, so a future CLI revision that stops unwrapping
/// does not silently break this decode either.
struct AgentCardEnvelope: Decodable {
  let data: [AgentCard]

  init(from decoder: Decoder) throws {
    if let array = try? [AgentCard](from: decoder) {
      data = array
      return
    }
    let c = try decoder.container(keyedBy: CodingKeys.self)
    data = try c.decode([AgentCard].self, forKey: .data)
  }

  enum CodingKeys: String, CodingKey { case data }
}

public enum AgentStatusMark: Equatable, Sendable {
  case ready
  case needsYou
  case failed
  case paused
  case notPublished
  case other(String)

  public init(statusRaw: String) {
    switch statusRaw {
    case "ready": self = .ready
    case "needs_input", "needs_attention", "needs_you": self = .needsYou
    case "failed", "error": self = .failed
    case "paused": self = .paused
    case "draft": self = .notPublished
    default: self = .other(statusRaw)
    }
  }
}

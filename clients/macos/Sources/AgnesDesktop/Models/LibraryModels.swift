import AgnesCore
import Foundation

/// Decoding helper: every optional wire key falls back rather than throwing,
/// so a server that has not yet grown a field does not break the client
/// (spec 5, "unknown fields must be ignored by clients").
extension KeyedDecodingContainer {
  func value<T: Decodable>(_ key: Key, default fallback: T) -> T {
    (try? decodeIfPresent(T.self, forKey: key)).flatMap { $0 } ?? fallback
  }

  /// A detail list the server sends as OBJECTS (`{"name": …}` — a plugin's
  /// `InnerItemSummary`/`CommandEntry`/`McpEntry`, a data package's table
  /// rows), or, in older hand-authored fixtures, as plain strings. Decoding
  /// it straight as `[String]` silently yielded `[]` against the real
  /// `agnes library show --json`, hiding every skill, command and table.
  /// An element with neither a string value nor a `name`/`id` is dropped.
  func names(_ key: Key) -> [String] {
    (value(key, default: [NamedListElement]())).compactMap(\.name)
  }

  /// An identity-bearing field
  /// (`Identifiable.id`, or a `key` used as one) must never silently
  /// default to `""` on absence or blank — that collapses distinct rows
  /// onto the same SwiftUI identity, and a caller cannot tell "the server
  /// omitted this" apart from "the id really is empty". Missing or empty
  /// throws a typed `DecodingError`, exactly like any other malformed
  /// field the strict half of this decoder already rejects.
  func requiredID(_ key: Key) throws -> String {
    let value = try? decodeIfPresent(String.self, forKey: key)
    guard let value, !value.isEmpty else {
      throw DecodingError.dataCorrupted(
        DecodingError.Context(
          codingPath: codingPath + [key],
          debugDescription: "missing or empty required identity field \"\(key.stringValue)\""))
    }
    return value
  }
}

public struct LibraryGeneratedFor: Decodable, Equatable, Sendable {
  public let accountId: String
  public let instanceId: String
  public let credential: String
}

public struct LibraryDefinitions: Decodable, Equatable, Sendable {
  public let semanticModels: Int
  public let metrics: Int
  public let glossaryTerms: Int
  public let browsePath: String?

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    semanticModels = c.value(.semanticModels, default: 0)
    metrics = c.value(.metrics, default: 0)
    glossaryTerms = c.value(.glossaryTerms, default: 0)
    browsePath = try? c.decodeIfPresent(String.self, forKey: .browsePath)
  }

  enum CodingKeys: String, CodingKey {
    case semanticModels, metrics, glossaryTerms, browsePath
  }
}

public struct LibraryCounts: Decodable, Equatable, Sendable {
  public let knowledge: Int
  public let capabilities: Int
  public let inStack: Int

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    knowledge = c.value(.knowledge, default: 0)
    capabilities = c.value(.capabilities, default: 0)
    inStack = c.value(.inStack, default: 0)
  }

  enum CodingKeys: String, CodingKey { case knowledge, capabilities, inStack }
}

public struct LibraryOwner: Decodable, Equatable, Sendable {
  public let kind: String
  public let label: String
  public let name: String?
  public let isMe: Bool

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    kind = c.value(.kind, default: "")
    label = c.value(.label, default: "")
    name = try? c.decodeIfPresent(String.self, forKey: .name)
    isMe = c.value(.isMe, default: false)
  }

  enum CodingKeys: String, CodingKey { case kind, label, name, isMe }
}

public struct LibrarySharing: Decodable, Equatable, Sendable {
  public let kind: String
  public let label: String

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    kind = c.value(.kind, default: "")
    label = c.value(.label, default: "")
  }

  enum CodingKeys: String, CodingKey { case kind, label }
}

/// One `actions.*` entry. `reason` is a closed vocabulary on the wire
/// (`already_member`, `not_member`, `required_by_admin`, `admin_only`,
/// `unsupported_kind`, `interactive_session_required`) but is kept as a
/// `String`: an unknown value must render as its server `label`, never crash.
public struct LibraryAction: Decodable, Equatable, Sendable {
  public let available: Bool
  public let reason: String?
  public let label: String?

  public init(available: Bool, reason: String?, label: String?) {
    self.available = available
    self.reason = reason
    self.label = label
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    available = c.value(.available, default: false)
    reason = try? c.decodeIfPresent(String.self, forKey: .reason)
    label = try? c.decodeIfPresent(String.self, forKey: .label)
  }

  enum CodingKeys: String, CodingKey { case available, reason, label }
}

public struct LibraryAccessActions: Decodable, Equatable, Sendable {
  public let add: LibraryAction
  public let remove: LibraryAction

  public init(add: LibraryAction, remove: LibraryAction) {
    self.add = add
    self.remove = remove
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    let none = LibraryAction(available: false, reason: nil, label: nil)
    add = c.value(.add, default: none)
    remove = c.value(.remove, default: none)
  }

  enum CodingKeys: String, CodingKey { case add, remove }
}

public struct LibraryAccess: Decodable, Equatable, Sendable {
  public let member: Bool
  public let requirement: String
  public let label: String?
  public let actions: LibraryAccessActions

  public init(member: Bool, requirement: String, label: String?, actions: LibraryAccessActions) {
    self.member = member
    self.requirement = requirement
    self.label = label
    self.actions = actions
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    member = c.value(.member, default: false)
    requirement = c.value(.requirement, default: "none")
    label = try? c.decodeIfPresent(String.self, forKey: .label)
    actions = c.value(
      .actions,
      default: LibraryAccessActions(
        add: LibraryAction(available: false, reason: nil, label: nil),
        remove: LibraryAction(available: false, reason: nil, label: nil)))
  }

  enum CodingKeys: String, CodingKey { case member, requirement, label, actions }

  /// The "none" default used whenever a row or detail is missing `access`
  /// entirely.
  public static let none = LibraryAccess(
    member: false, requirement: "none", label: nil,
    actions: LibraryAccessActions(
      add: LibraryAction(available: false, reason: nil, label: nil),
      remove: LibraryAction(available: false, reason: nil, label: nil)))
}

public struct LibraryBacking: Decodable, Equatable, Sendable {
  public let service: String
  public let type: String
}

public struct LibraryRow: Decodable, Equatable, Sendable, Identifiable {
  /// The row's plain id within its `kind` (the server's `id` field).
  public let id: String
  public let kind: String
  /// Stable cross-kind identity (`"<kind>:<id>"`), also what `search`'s
  /// native `open` target names.
  public let key: String
  public let backing: LibraryBacking?
  public let name: String
  public let description: String?
  public let owner: LibraryOwner
  public let sharing: LibrarySharing
  public let access: LibraryAccess
  public let detailPath: String?

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    kind = c.value(.kind, default: "")
    id = try c.requiredID(.id)
    key = c.value(.key, default: "\(kind):\(id)")
    backing = try? c.decodeIfPresent(LibraryBacking.self, forKey: .backing)
    name = c.value(.name, default: "")
    description = try? c.decodeIfPresent(String.self, forKey: .description)
    owner = c.value(.owner, default: LibraryOwner.empty)
    sharing = c.value(.sharing, default: LibrarySharing.empty)
    access = c.value(.access, default: LibraryAccess.none)
    detailPath = try? c.decodeIfPresent(String.self, forKey: .detailPath)
  }

  enum CodingKeys: String, CodingKey {
    case key, kind, id, backing, name, description, owner, sharing, access, detailPath
  }
}

extension LibraryOwner {
  static let empty = LibraryOwner(kind: "", label: "", name: nil, isMe: false)

  init(kind: String, label: String, name: String?, isMe: Bool) {
    self.kind = kind
    self.label = label
    self.name = name
    self.isMe = isMe
  }
}

extension LibrarySharing {
  static let empty = LibrarySharing(kind: "", label: "")

  init(kind: String, label: String) {
    self.kind = kind
    self.label = label
  }
}

public struct LibrarySection: Decodable, Equatable, Sendable, Identifiable {
  public let key: String
  public let label: String
  public let lede: String?
  public let total: Int
  public let rows: [LibraryRow]

  public var id: String { key }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    key = try c.requiredID(.key)
    label = c.value(.label, default: "")
    lede = try? c.decodeIfPresent(String.self, forKey: .lede)
    total = c.value(.total, default: 0)
    rows = c.value(.rows, default: [])
  }

  enum CodingKeys: String, CodingKey { case key, label, lede, total, rows }
}

public struct LibraryTab: Decodable, Equatable, Sendable, Identifiable {
  public let key: String
  public let label: String
  public let sections: [LibrarySection]

  public var id: String { key }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    key = try c.requiredID(.key)
    label = c.value(.label, default: "")
    sections = c.value(.sections, default: [])
  }

  enum CodingKeys: String, CodingKey { case key, label, sections }
}

/// `library add|remove --json`'s real wrapper — see
/// `AgnesCLIOutputParser.parseLibraryRow`.
struct LibraryRowEnvelope: Decodable {
  let row: LibraryRow
}

public struct LibraryModel: Decodable, Equatable, Sendable {
  public let generatedFor: LibraryGeneratedFor
  public let definitions: LibraryDefinitions
  public let counts: LibraryCounts
  public let tabs: [LibraryTab]
  public let nextCursor: String?
}

/// `library show <kind> <id>`: the real, NESTED `{"row": ..., "detail": ...,
/// "access": ...}` body (verified against `cli/commands/library.py:170-201`
/// and `app/api/library.py:360-383`, read-only, on
/// `pd-desktop-web-ia-parity`) — `row` carries the row's own identity fields
/// (the same shape `library list` serializes), `detail` is a free-form,
/// kind-specific bag of extra fields (`use_cases`/`skills`/`agents`/…), and
/// top-level `access` is `row.access` re-served at the top for convenience
/// (`match.wire["access"]`, verified identical). Every kind-specific
/// `detail` field is optional; a kind that does not carry one simply leaves
/// it empty.
public struct LibraryDetail: Decodable, Equatable, Sendable {
  public let kind: String
  public let detailId: String
  public let name: String
  public let description: String?
  public let version: String?
  public let tagline: String?
  public let useCases: [String]
  public let skills: [String]
  public let agents: [String]
  public let commands: [String]
  public let mcpServers: [String]
  public let tables: [String]
  public let state: String?
  public let url: String?
  public let syncState: String?
  public let access: LibraryAccess
  public let detailPath: String?

  private struct RowFields: Decodable {
    let kind: String
    let id: String
    let name: String
    let description: String?
    let detailPath: String?

    init(from decoder: Decoder) throws {
      let c = try decoder.container(keyedBy: CodingKeys.self)
      kind = c.value(.kind, default: "")
      id = try c.requiredID(.id)
      name = c.value(.name, default: "")
      description = try? c.decodeIfPresent(String.self, forKey: .description)
      detailPath = try? c.decodeIfPresent(String.self, forKey: .detailPath)
    }

    enum CodingKeys: String, CodingKey { case kind, id, name, description, detailPath }
  }

  private struct DetailFields: Decodable {
    let version: String?
    let tagline: String?
    let useCases: [String]
    let skills: [String]
    let agents: [String]
    let commands: [String]
    let mcpServers: [String]
    let tables: [String]
    let state: String?
    let url: String?
    let syncState: String?

    init(from decoder: Decoder) throws {
      let c = try decoder.container(keyedBy: CodingKeys.self)
      version = try? c.decodeIfPresent(String.self, forKey: .version)
      tagline = try? c.decodeIfPresent(String.self, forKey: .tagline)
      // `UseCase` objects on a curated plugin (`{"title", "description",
      // "prompt"}`), listed by title; plain strings still decode.
      useCases = c.names(.useCases)
      skills = c.names(.skills)
      agents = c.names(.agents)
      commands = c.names(.commands)
      // The real curated-plugin payload names the list `mcps`
      // (`PluginDetailResponse.mcps`); `mcp_servers` is the spec's name.
      let mcps = c.names(.mcps)
      mcpServers = mcps.isEmpty ? c.names(.mcpServers) : mcps
      tables = c.names(.tables)
      state = try? c.decodeIfPresent(String.self, forKey: .state)
      url = try? c.decodeIfPresent(String.self, forKey: .url)
      syncState = try? c.decodeIfPresent(String.self, forKey: .syncState)
    }

    enum CodingKeys: String, CodingKey {
      case version, tagline, useCases, skills, agents, commands, mcpServers, mcps, tables, state
      case url, syncState
    }

    private init() {
      version = nil
      tagline = nil
      useCases = []
      skills = []
      agents = []
      commands = []
      mcpServers = []
      tables = []
      state = nil
      url = nil
      syncState = nil
    }

    static let empty = DetailFields()
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    let row = try c.decode(RowFields.self, forKey: .row)
    kind = row.kind
    detailId = row.id
    name = row.name
    description = row.description
    detailPath = row.detailPath
    let detail = c.value(.detail, default: DetailFields.empty)
    version = detail.version
    tagline = detail.tagline
    useCases = detail.useCases
    skills = detail.skills
    agents = detail.agents
    commands = detail.commands
    mcpServers = detail.mcpServers
    tables = detail.tables
    state = detail.state
    url = detail.url
    syncState = detail.syncState
    access = c.value(.access, default: LibraryAccess.none)
  }

  enum CodingKeys: String, CodingKey { case row, detail, access }
}

/// The v1 filter subset (spec 3.3: kind, "Not added yet", "Yours or shared";
/// every other web facet is deferred).
///
/// The spec's `[--filter kind=<k>,not_added,yours|shared]` is notation for
/// an alternation, not a single wire token — the real CLI contract has
/// `yours` and `shared` as two separate tokens
/// (`app/library_model.py::_FIXED_FILTER_TOKENS`, verified read-only on
/// `pd-desktop-web-ia-parity`). Sending both together does not union them
/// either: `build_library_model`'s per-row predicate is
/// `all(_row_matches_filter(c, tok) for tok in query.filters)` — an
/// intersection — and `yours` (`ownership in (mine, shared_by_me)`) and
/// `shared` (`ownership in (shared_with_me, admin_visible)`) partition a
/// disjoint set, so `--filter yours --filter shared` together can never
/// match any row. There is no combined "Yours or shared" the server can
/// answer, so the single menu item is gone; `.yours` and `.shared` are the
/// two independent filters the web's own ownership facet offers.
public enum LibraryFilter: Equatable, Hashable, Sendable {
  case kind(String)
  case notAdded
  case yours
  case shared

  public var cliValue: String {
    switch self {
    case .kind(let value): "kind=\(value)"
    case .notAdded: "not_added"
    case .yours: "yours"
    case .shared: "shared"
    }
  }
}

/// The web `#lib-sort` options, in the web's order. The spec's prose says
/// "the web's six options" while the recorded web evidence enumerates eight
/// (`Recently added / Oldest first / Name A-Z / Name Z-A / Owner A-Z /
/// Owner Z-A / Sharing A-Z / Sharing Z-A`); the enumerated list wins, and an
/// unknown `--sort` value is rejected by the server rather than guessed here.
public enum LibrarySort: String, CaseIterable, Equatable, Sendable {
  case recentlyAdded = "recently_added"
  case oldestFirst = "oldest_first"
  case nameAsc = "name_asc"
  case nameDesc = "name_desc"
  case ownerAsc = "owner_asc"
  case ownerDesc = "owner_desc"
  case sharingAsc = "sharing_asc"
  case sharingDesc = "sharing_desc"
}

public struct LibraryQuery: Equatable, Sendable {
  public var tab: String?
  public var section: String?
  public var query: String?
  public var filters: [LibraryFilter]
  public var sort: LibrarySort?
  public var inStack: Bool
  public var limit: Int?
  public var cursor: String?

  public init(
    tab: String? = nil,
    section: String? = nil,
    query: String? = nil,
    filters: [LibraryFilter] = [],
    sort: LibrarySort? = nil,
    inStack: Bool = false,
    limit: Int? = nil,
    cursor: String? = nil
  ) {
    self.tab = tab
    self.section = section
    self.query = query
    self.filters = filters
    self.sort = sort
    self.inStack = inStack
    self.limit = limit
    self.cursor = cursor
  }
}

extension LibrarySort {
  /// The catalog label shown in the sort menu (spec 3.3), in the web's own
  /// wording.
  public var label: String {
    switch self {
    case .recentlyAdded: Vocabulary.librarySortRecentlyAdded
    case .oldestFirst: Vocabulary.librarySortOldestFirst
    case .nameAsc: Vocabulary.librarySortNameAsc
    case .nameDesc: Vocabulary.librarySortNameDesc
    case .ownerAsc: Vocabulary.librarySortOwnerAsc
    case .ownerDesc: Vocabulary.librarySortOwnerDesc
    case .sharingAsc: Vocabulary.librarySortSharingAsc
    case .sharingDesc: Vocabulary.librarySortSharingDesc
    }
  }
}

// The following small value-type helpers exist purely so
// `LibraryBrowseModel` can splice the server's authoritative row for a
// mutation back into an already-loaded page without a whole re-fetch
// (spec 5.2). The wire-decoded `init(from:)` above stays the only path JSON
// ever uses; these memberwise inits are a desktop-only convenience.
extension LibrarySection {
  init(key: String, label: String, lede: String?, total: Int, rows: [LibraryRow]) {
    self.key = key
    self.label = label
    self.lede = lede
    self.total = total
    self.rows = rows
  }

  /// `loadMore()`'s append — `total` defaults to this section's own
  /// (unchanged across pages of the same tab/filter), but a caller may
  /// pass the fresher page's own count instead.
  func appending(rows newRows: [LibraryRow], total newTotal: Int? = nil) -> LibrarySection {
    LibrarySection(key: key, label: label, lede: lede, total: newTotal ?? total, rows: rows + newRows)
  }
}

extension LibraryTab {
  init(key: String, label: String, sections: [LibrarySection]) {
    self.key = key
    self.label = label
    self.sections = sections
  }

  /// `addingToTotal` lets an in-place insert (a fresh upload or add whose
  /// key was not already on the page) keep the section's displayed count
  /// honest without a full re-fetch; a plain replace passes 0.
  func replacingSection(at index: Int, rows: [LibraryRow], addingToTotal: Int = 0) -> LibraryTab {
    var updated = sections
    let section = updated[index]
    updated[index] = LibrarySection(
      key: section.key, label: section.label, lede: section.lede,
      total: section.total + addingToTotal, rows: rows)
    return LibraryTab(key: key, label: label, sections: updated)
  }
}

extension LibraryModel {
  // `LibraryModel` has no custom `init(from:)`, so Swift already
  // synthesizes the memberwise initializer this file's `replacingTabs`
  // needs — unlike `LibrarySection`/`LibraryTab` below, which declare their
  // own decoder-only `init(from:)` and so lose the synthesized one.

  func replacingTabs(_ tabs: [LibraryTab]) -> LibraryModel {
    LibraryModel(
      generatedFor: generatedFor, definitions: definitions, counts: counts, tabs: tabs,
      nextCursor: nextCursor)
  }

  /// `loadMore()` advances (or clears) the cursor to whatever the
  /// freshly-fetched page reported.
  func withNextCursor(_ cursor: String?) -> LibraryModel {
    LibraryModel(
      generatedFor: generatedFor, definitions: definitions, counts: counts, tabs: tabs,
      nextCursor: cursor)
  }
}

/// One element of a detail list: a bare string, or an object whose `name`
/// (falling back to `title`, then `id`) is what the detail sheet lists.
struct NamedListElement: Decodable {
  let name: String?

  init(from decoder: Decoder) throws {
    if let text = try? decoder.singleValueContainer().decode(String.self) {
      name = text
      return
    }
    let c = try decoder.container(keyedBy: CodingKeys.self)
    let candidate =
      (try? c.decodeIfPresent(String.self, forKey: .name))
      ?? (try? c.decodeIfPresent(String.self, forKey: .title))
      ?? (try? c.decodeIfPresent(String.self, forKey: .id))
    name = candidate.flatMap { $0 }.flatMap { $0.isEmpty ? nil : $0 }
  }

  enum CodingKeys: String, CodingKey { case name, title, id }
}

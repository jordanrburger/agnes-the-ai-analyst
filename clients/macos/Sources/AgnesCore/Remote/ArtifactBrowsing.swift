import Foundation

public enum RemoteArtifactScope: String, CaseIterable, Identifiable, Sendable {
  case all
  case mine
  case shared
  case watching

  public var id: String { rawValue }
}

public enum RemoteArtifactSort: String, CaseIterable, Identifiable, Sendable {
  case relevance
  case updated
  case created
  case title

  public static let browsing: [RemoteArtifactSort] = [.updated, .created, .title]

  public var id: String { rawValue }
}

public enum RemoteFilterKind: String, CaseIterable, Identifiable, Sendable {
  case space
  case owner
  case status
  case label
  case tag
  case data

  public var id: String { rawValue }

  public var parameter: String {
    switch self {
    case .space: "space"
    case .owner: "owner"
    case .status: "status"
    case .label: "tag"
    case .tag: "keyword"
    case .data: "has_live_data"
    }
  }
}

public struct RemoteFilterValue: Hashable, Sendable {
  public let id: String
  public let title: String

  public init(id: String, title: String) {
    self.id = id
    self.title = title
  }
}

public struct RemoteArtifactFilters: Equatable, Sendable {
  private var values: [RemoteFilterKind: RemoteFilterValue] = [:]

  public init() {}

  public subscript(kind: RemoteFilterKind) -> RemoteFilterValue? {
    get { values[kind] }
    set { values[kind] = newValue }
  }

  public var count: Int { values.count }
  public var isEmpty: Bool { values.isEmpty }
  public var chosen: [RemoteFilterKind] { RemoteFilterKind.allCases.filter { values[$0] != nil } }
}

public struct RemoteArtifactQuery: Equatable, Sendable {
  public static let termLimit = 200

  public var scope: RemoteArtifactScope
  public var term: String
  public var sort: RemoteArtifactSort
  public var filters: RemoteArtifactFilters
  public var onlySpaces: Bool

  public init(
    scope: RemoteArtifactScope = .all, term: String = "", sort: RemoteArtifactSort = .updated,
    filters: RemoteArtifactFilters = RemoteArtifactFilters(), onlySpaces: Bool = false
  ) {
    self.scope = scope
    self.term = String(term.trimmingCharacters(in: .whitespacesAndNewlines).prefix(Self.termLimit))
    self.sort = sort
    self.filters = filters
    self.onlySpaces = onlySpaces
  }

  public var searching: Bool { !term.isEmpty }
  public var narrowed: Bool { searching || !filters.isEmpty }

  public func keeps(_ row: RemoteArtifactRow) -> Bool { scope != .shared || row.sentToMe }

  public var effectiveSort: RemoteArtifactSort {
    if sort == .relevance && !searching { return .updated }
    return sort
  }

  public func listItems(offset: Int, limit: Int) -> [URLQueryItem] {
    facetItems + [
      URLQueryItem(name: "sort", value: effectiveSort.rawValue),
      URLQueryItem(name: "limit", value: String(limit)),
      URLQueryItem(name: "offset", value: String(offset)),
    ]
  }

  public var facetItems: [URLQueryItem] {
    var items = [
      URLQueryItem(name: "view", value: scope == .mine || scope == .shared ? scope.rawValue : "all"),
      URLQueryItem(name: "include_trashed", value: "false"),
    ]
    if scope == .watching { items.append(URLQueryItem(name: "watching", value: "true")) }
    if onlySpaces {
      items.append(URLQueryItem(name: "is_space", value: "true"))
    } else if !searching {
      items.append(URLQueryItem(name: "is_space", value: "false"))
    }
    if searching { items.append(URLQueryItem(name: "q", value: term)) }
    for kind in filters.chosen {
      items.append(URLQueryItem(name: kind.parameter, value: filters[kind]?.id))
    }
    return items
  }
}

public struct RemoteRecentEntry: Identifiable, Equatable, Sendable {
  public let id: String
  public let title: String?
  public let openedAt: String
  public let ownerName: String?
  public let isFinal: Bool
  public let coverURL: String?
  public let changed: Bool
}

public struct RemoteRecentPage: Equatable, Sendable {
  public let entries: [RemoteRecentEntry]
  public let cursor: String?

  public static func decode(_ value: JSONValue) -> RemoteRecentPage? {
    guard let rows = value["items"]?.arrayValue else { return nil }
    let entries = rows.compactMap { row -> RemoteRecentEntry? in
      guard let id = remoteText(row["artifact_id"]), row["accessible"]?.boolValue == true,
        row["status"]?.stringValue != "trashed", let opened = remoteText(row["last_opened_at"])
      else { return nil }
      return RemoteRecentEntry(
        id: id, title: remoteText(row["title"]), openedAt: opened, ownerName: remoteText(row["owner_name"]),
        isFinal: row["status"]?.stringValue == "final", coverURL: remoteText(row["cover_url"]),
        changed: row["changed_since_opened"]?.boolValue ?? false)
    }
    return RemoteRecentPage(entries: entries, cursor: remoteText(value["next_cursor"]))
  }
}

public enum RemoteFailure: Equatable, Sendable {
  case signIn
  case noAccess
  case updating
  case restarting
  case offline
  case other

  public static let awayStatuses: Set<Int> = [502, 503, 504]
  public static let updatingCode = "server_upgrading"

  public static func of(_ error: Error) -> RemoteFailure {
    guard let rest = error as? AgnesRESTError else { return .other }
    switch rest {
    case .notSignedIn, .unauthorized: return .signIn
    case .forbidden, .notFound: return .noAccess
    case .offline: return .offline
    case .server(let status, let code, _) where awayStatuses.contains(status):
      return code == updatingCode ? .updating : .restarting
    case .server, .conflict, .tooLarge, .decoding: return .other
    }
  }
}

public enum RemotePageLookup: Equatable, Sendable {
  case home
  case page(String)
  case missing
}

extension AgnesRESTClient {
  public func recentArtifacts(cursor: String? = nil, limit: Int = 12) async throws -> RemoteRecentPage {
    var query = [URLQueryItem(name: "limit", value: String(limit))]
    if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
    guard let page = RemoteRecentPage.decode(try await get("/api/me/recent-artifacts", query: query)) else {
      throw AgnesRESTError.decoding
    }
    return page
  }

  public func artifactByShare(_ shareID: String) async throws -> RemoteArtifact {
    guard let found = RemoteArtifact.decode(try await get("/api/artifacts/by-share/\(Self.segment(shareID))")) else {
      throw AgnesRESTError.decoding
    }
    return found
  }

  public func artifactByCode(_ words: String) async throws -> RemoteArtifact {
    guard let found = RemoteArtifact.decode(try await get("/api/artifacts/by-code/\(Self.segment(words))")) else {
      throw AgnesRESTError.decoding
    }
    return found
  }

  public func resolveArtifactID(_ ref: RemoteArtifactLinkRef) async throws -> String {
    switch ref {
    case .id(let id): id
    case .share(let share): try await artifactByShare(share).id
    case .words(let words): try await artifactByCode(words).id
    }
  }

  public func lookUpPage(artifactID: String, ref: String) async throws -> RemotePageLookup {
    if ref == "home" { return .home }
    do {
      let value = try await get(Self.artifactPath(artifactID) + "/pages/\(Self.segment(ref))")
      if value["kind"]?.stringValue == "home" { return .home }
      guard let id = remoteText(value["id"]) else { throw AgnesRESTError.decoding }
      return .page(id)
    } catch AgnesRESTError.notFound {
      return .missing
    }
  }

  public func spaceHomeMode(id: String) async throws -> String? {
    do {
      return try await spaceIndex(id: id, offset: 0, limit: 1).homeMode
    } catch let error as AgnesRESTError where Self.hasNoSpaceIndex(error) {
      return nil
    }
  }

  public static func hasNoSpaceIndex(_ error: AgnesRESTError) -> Bool {
    guard case .notFound(let code) = error else { return false }
    switch code {
    case "artifact_knowledge_spaces_disabled", "artifact_space_reader_disabled", "not_found", nil: return true
    default: return false
    }
  }

  public func setCommentStatus(
    artifactID: String, threadID: String, status: RemoteCommentStatus, addressedIn: Int?
  ) async throws {
    var fields: [String: JSONValue] = ["status": .string(status.rawValue)]
    if let addressedIn { fields["addressed_in_version"] = .number(Double(addressedIn)) }
    _ = try await patch(Self.commentsPath(artifactID) + "/\(Self.segment(threadID))", body: .object(fields))
  }
}

import AgnesCore
import Foundation

public enum ArtifactView: String, CaseIterable, Identifiable, Sendable {
  case all
  case mine
  case shared
  case watching

  public var id: String { rawValue }

  var title: String {
    switch self {
    case .all: Vocabulary.artifactsViewAll
    case .mine: Vocabulary.artifactsViewMine
    case .shared: Vocabulary.artifactsViewShared
    case .watching: Vocabulary.artifactsViewWatching
    }
  }

  var cliArguments: [String] {
    switch self {
    case .all: ["--view", "all"]
    case .mine: ["--view", "mine"]
    case .shared: ["--view", "shared"]
    case .watching: ["--view", "all", "--watching"]
    }
  }
}

public enum ArtifactStatusFilter: String, CaseIterable, Identifiable, Sendable {
  case any
  case draft
  case final

  public var id: String { rawValue }

  var title: String {
    switch self {
    case .any: Vocabulary.artifactsStatusAny
    case .draft: Vocabulary.artifactsStatusDraft
    case .final: Vocabulary.artifactsStatusFinal
    }
  }
}

public enum ArtifactSort: String, CaseIterable, Identifiable, Sendable {
  case updated
  case created
  case title

  public var id: String { rawValue }

  var title: String {
    switch self {
    case .updated: Vocabulary.artifactsSortUpdated
    case .created: Vocabulary.artifactsSortCreated
    case .title: Vocabulary.artifactsSortTitle
    }
  }
}

public struct ArtifactQuery: Equatable, Sendable {
  public var view: ArtifactView
  public var search: String
  public var status: ArtifactStatusFilter
  public var sort: ArtifactSort
  public var offset: Int
  public var limit: Int

  public init(
    view: ArtifactView = .all, search: String = "", status: ArtifactStatusFilter = .any,
    sort: ArtifactSort = .updated, offset: Int = 0, limit: Int = 24
  ) {
    self.view = view
    self.search = search
    self.status = status
    self.sort = sort
    self.offset = offset
    self.limit = limit
  }

  public var isNarrowed: Bool { !search.isEmpty || status != .any }

  var cliArguments: [String] {
    var arguments = ["artifact", "list"] + view.cliArguments
    if status != .any { arguments += ["--status", status.rawValue] }
    arguments += [
      "--sort", sort.rawValue, "--limit", String(limit),
      "--offset", String(offset), "--exclude-trashed", "--envelope", "--json",
    ]
    if !search.isEmpty { arguments += ["--", search] }
    return arguments
  }
}

public enum ArtifactAccess: String, Sendable {
  case onlyOwner = "only_owner"
  case selected
  case everyone
  case publicLink = "public"

  var title: String {
    switch self {
    case .onlyOwner: Vocabulary.artifactsAccessPrivate
    case .selected: Vocabulary.artifactsAccessSelected
    case .everyone: Vocabulary.artifactsAccessEveryone
    case .publicLink: Vocabulary.artifactsAccessPublic
    }
  }

  var systemImage: String {
    switch self {
    case .onlyOwner: "lock"
    case .selected: "person.2"
    case .everyone: "building.2"
    case .publicLink: "globe"
    }
  }
}

private func text(_ value: JSONValue, _ key: String) -> String? {
  guard let field = value[key], !field.isNull, let string = field.stringValue, !string.isEmpty
  else { return nil }
  return string
}

private func strings(_ value: JSONValue, _ key: String) -> [String] {
  value[key]?.arrayValue?.compactMap(\.stringValue) ?? []
}

public struct ArtifactRow: Identifiable, Equatable, Sendable {
  public let id: String
  public var title: String
  public var summary: String?
  public var ownerName: String?
  public var access: ArtifactAccess?
  public var status: String
  public var updatedAt: String?
  public var openComments: Int?
  public var tags: [String]
  public var topics: [String]
  public var isWatched: Bool
  public var url: String?
  public var agentName: String?
  public var headVersion: Int?

  public init(
    id: String, title: String, summary: String? = nil, ownerName: String? = nil,
    access: ArtifactAccess? = nil, status: String = "draft", updatedAt: String? = nil,
    openComments: Int? = nil, tags: [String] = [], topics: [String] = [], isWatched: Bool = false,
    url: String? = nil, agentName: String? = nil, headVersion: Int? = nil
  ) {
    self.id = id
    self.title = title
    self.summary = summary
    self.ownerName = ownerName
    self.access = access
    self.status = status
    self.updatedAt = updatedAt
    self.openComments = openComments
    self.tags = tags
    self.topics = topics
    self.isWatched = isWatched
    self.url = url
    self.agentName = agentName
    self.headVersion = headVersion
  }

  static func decode(_ value: JSONValue) -> ArtifactRow? {
    guard let id = text(value, "id") else { return nil }
    return ArtifactRow(
      id: id,
      title: text(value, "title") ?? id,
      summary: text(value, "head_summary"),
      ownerName: text(value, "owner_name") ?? text(value, "owner_email"),
      access: text(value, "access_label").flatMap(ArtifactAccess.init(rawValue:)),
      status: text(value, "status") ?? "draft",
      updatedAt: text(value, "updated_at"),
      openComments: value["open_comments"]?.intValue,
      tags: strings(value, "my_tags"),
      topics: strings(value, "head_topics"),
      isWatched: value["i_watch"]?.boolValue ?? false,
      url: text(value, "url"),
      agentName: text(value, "created_by_agent_name"),
      headVersion: value["head_version"]?.intValue)
  }

  var statusTitle: String {
    status == "final" ? Vocabulary.artifactsStatusFinal : Vocabulary.artifactsStatusDraft
  }
}

public struct ArtifactPage: Equatable, Sendable {
  public let rows: [ArtifactRow]
  public let total: Int
  public let offset: Int

  public init(rows: [ArtifactRow], total: Int, offset: Int) {
    self.rows = rows
    self.total = total
    self.offset = offset
  }

  static func decode(_ value: JSONValue) throws -> ArtifactPage {
    guard let data = value["data"]?.arrayValue else {
      throw AgnesCLIError.invalidJSON("artifact list --envelope carried no data array")
    }
    let rows = data.compactMap(ArtifactRow.decode)
    return ArtifactPage(
      rows: rows, total: value["total"]?.intValue ?? rows.count,
      offset: value["offset"]?.intValue ?? 0)
  }
}

public struct ArtifactDetail: Equatable, Sendable {
  public let id: String
  public var title: String
  public var status: String
  public var url: String?
  public var headVersion: Int?
  public var commentsOpen: Bool

  public init(
    id: String, title: String, status: String = "draft", url: String? = nil,
    headVersion: Int? = nil, commentsOpen: Bool = true
  ) {
    self.id = id
    self.title = title
    self.status = status
    self.url = url
    self.headVersion = headVersion
    self.commentsOpen = commentsOpen
  }

  static func decode(_ value: JSONValue) throws -> ArtifactDetail {
    guard let id = text(value, "id") else {
      throw AgnesCLIError.invalidJSON("artifact show carried no id")
    }
    return ArtifactDetail(
      id: id, title: text(value, "title") ?? id, status: text(value, "status") ?? "draft",
      url: text(value, "url"), headVersion: value["head_version"]?.intValue,
      commentsOpen: value["comments_open"]?.boolValue ?? true)
  }
}

public struct ArtifactVersionRow: Identifiable, Equatable, Sendable {
  public let number: Int
  public var state: String?
  public var note: String?
  public var createdAt: String?

  public var id: Int { number }

  static func decodeList(_ value: JSONValue) -> [ArtifactVersionRow] {
    (value["data"]?.arrayValue ?? []).compactMap { row in
      guard let number = row["number"]?.intValue else { return nil }
      return ArtifactVersionRow(
        number: number, state: text(row, "state"), note: text(row, "note"),
        createdAt: text(row, "created_at") ?? text(row, "finalized_at"))
    }
    .sorted { $0.number > $1.number }
  }
}

public struct ArtifactCommentReply: Identifiable, Equatable, Sendable {
  public let id: String
  public var body: String
  public var authorName: String?
  public var createdAt: String?
}

public struct ArtifactCommentThread: Identifiable, Equatable, Sendable {
  public let id: String
  public var title: String?
  public var body: String
  public var quote: String?
  public var authorName: String?
  public var status: String
  public var versionNumber: Int?
  public var createdAt: String?
  public var replies: [ArtifactCommentReply]

  static func decode(_ value: JSONValue) -> ArtifactCommentThread? {
    guard let id = text(value, "id") else { return nil }
    let replies: [ArtifactCommentReply] = (value["replies"]?.arrayValue ?? []).compactMap { reply in
      guard let replyID = text(reply, "id") else { return nil }
      return ArtifactCommentReply(
        id: replyID, body: text(reply, "body") ?? "", authorName: text(reply, "author_name"),
        createdAt: text(reply, "created_at"))
    }
    return ArtifactCommentThread(
      id: id, title: text(value, "title"), body: text(value, "body") ?? "",
      quote: value["selector"].flatMap { text($0, "exact") }, authorName: text(value, "author_name"),
      status: text(value, "status") ?? "open", versionNumber: value["version_number"]?.intValue,
      createdAt: text(value, "created_at"), replies: replies)
  }
}

public struct ArtifactComments: Equatable, Sendable {
  public var threads: [ArtifactCommentThread]
  public var mayComment: Bool

  static func decode(_ value: JSONValue) -> ArtifactComments {
    ArtifactComments(
      threads: (value["data"]?.arrayValue ?? []).compactMap(ArtifactCommentThread.decode),
      mayComment: value["may_comment"]?.boolValue ?? false)
  }
}

public struct ArtifactText: Equatable, Sendable {
  public var content: String
  public var version: Int?
  public var truncated: Bool

  static func decode(_ value: JSONValue) -> ArtifactText {
    ArtifactText(
      content: withoutHTMLComments(value["content"]?.stringValue ?? ""),
      version: value["version"]?.intValue,
      truncated: value["truncated"]?.boolValue ?? false)
  }

  static func withoutHTMLComments(_ text: String) -> String {
    var output: [Substring] = []
    var fence: Substring?
    var inComment = false
    for line in text.split(separator: "\n", omittingEmptySubsequences: false) {
      let trimmed = line.drop(while: { $0 == " " || $0 == "\t" })
      if !inComment, let marker = fence {
        output.append(line)
        if trimmed.hasPrefix(marker),
          trimmed.dropFirst(marker.count).allSatisfy({ $0 == " " || $0 == "\t" })
        {
          fence = nil
        }
        continue
      }
      if !inComment, let first = trimmed.first, first == "`" || first == "~" {
        let run = trimmed.prefix(while: { $0 == first })
        if run.count >= 3 {
          fence = run
          output.append(line)
          continue
        }
      }
      var kept = ""
      var removedAny = false
      var rest = line[...]
      while !rest.isEmpty {
        if inComment {
          removedAny = true
          guard let close = rest.range(of: "-->") else { rest = ""; break }
          rest = rest[close.upperBound...]
          inComment = false
          if kept.hasSuffix(" ") || kept.isEmpty, rest.first == " " { rest = rest.dropFirst() }
        } else if let open = rest.range(of: "<!--") {
          kept += rest[..<open.lowerBound]
          rest = rest[open.upperBound...]
          inComment = true
          removedAny = true
          continue
        } else {
          kept += rest
          rest = ""
        }
      }
      if removedAny && kept.allSatisfy({ $0 == " " || $0 == "\t" }) { continue }
      output.append(Substring(kept))
    }
    return output.joined(separator: "\n")
  }
}

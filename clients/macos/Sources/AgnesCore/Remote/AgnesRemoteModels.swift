import Foundation

func remoteText(_ value: JSONValue?) -> String? {
  guard let trimmed = value?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty
  else { return nil }
  return trimmed
}

func remoteStrings(_ value: JSONValue?) -> [String] {
  (value?.arrayValue ?? []).compactMap { remoteText($0) }
}

public struct RemoteSearchSection: Equatable, Sendable {
  public let heading: String
  public let pageTitle: String?
  public let pageID: String?
}

public struct RemoteArtifactRow: Identifiable, Equatable, Sendable {
  public static let everyoneGroup = "everyone"

  public let id: String
  public let title: String?
  public let ownerName: String?
  public let updatedAt: String?
  public let coverURL: String?
  public let isSpace: Bool
  public let isFinal: Bool
  public let snippet: String?
  public let section: RemoteSearchSection?
  public let myTags: [String]
  public let topics: [String]
  public let spaceMemberCount: Int?
  public let sentToMe: Bool
  public var summary: String? = nil
  public var openComments: Int? = nil
  public var isWatched = false
  public var headVersion: Int? = nil

  public static func decode(_ value: JSONValue) -> RemoteArtifactRow? {
    guard let id = remoteText(value["id"]) else { return nil }
    let section = value["best_section"].flatMap { raw -> RemoteSearchSection? in
      let heading = remoteText(raw["heading"]) ?? ""
      let pageTitle = remoteText(raw["page_title"])
      let pageID = remoteText(raw["page_id"])
      guard !heading.isEmpty || pageTitle != nil || pageID != nil else { return nil }
      return RemoteSearchSection(heading: heading, pageTitle: pageTitle, pageID: pageID)
    }
    let allTopics = remoteStrings(value["all_topics"])
    return RemoteArtifactRow(
      id: id,
      title: remoteText(value["title"]),
      ownerName: remoteText(value["owner_name"]) ?? remoteText(value["owner_email"]),
      updatedAt: remoteText(value["effective_updated_at"]) ?? remoteText(value["updated_at"])
        ?? remoteText(value["created_at"]),
      coverURL: remoteText(value["cover_url"]),
      isSpace: value["is_space"]?.boolValue ?? false,
      isFinal: value["status"]?.stringValue == "final",
      snippet: remoteText(value["search_snippet"]),
      section: section,
      myTags: remoteStrings(value["my_tags"]),
      topics: allTopics.isEmpty ? remoteStrings(value["head_topics"]) : allTopics,
      spaceMemberCount: value["space_member_count"]?.intValue,
      sentToMe: (value["shared_directly"] == nil && value["via_group_ids"] == nil)
        || value["shared_directly"]?.boolValue == true
        || remoteStrings(value["via_group_ids"]).contains { $0 != everyoneGroup },
      summary: remoteText(value["head_summary"]),
      openComments: value["open_comments"]?.intValue,
      isWatched: value["i_watch"]?.boolValue ?? false,
      headVersion: value["head_version"]?.intValue)
  }
}

public struct RemoteArtifactList: Equatable, Sendable {
  public let rows: [RemoteArtifactRow]
  public let total: Int
  public let received: Int
  public let degraded: Bool
  public let partial: Bool

  public static func decode(_ value: JSONValue) -> RemoteArtifactList {
    let raw = value["data"]?.arrayValue ?? []
    let rows = raw.compactMap(RemoteArtifactRow.decode)
    return RemoteArtifactList(
      rows: rows, total: value["total"]?.intValue ?? rows.count, received: raw.count,
      degraded: value["search_mode"]?.stringValue == "degraded", partial: value["partial"]?.boolValue ?? false)
  }
}

public struct RemoteFacetChoice: Identifiable, Equatable, Sendable {
  public let id: String
  public let title: String
  public let count: Int?

  public init(id: String, title: String, count: Int?) {
    self.id = id
    self.title = title
    self.count = count
  }
}

public struct RemoteArtifactFacets: Equatable, Sendable {
  public let total: Int?
  public let spaces: [RemoteFacetChoice]?
  public let owners: [RemoteFacetChoice]?
  public let myLabels: [RemoteFacetChoice]?
  public let topics: [RemoteFacetChoice]?
  public let statusCounts: [String: Int]

  public static func decode(_ value: JSONValue) -> RemoteArtifactFacets {
    func rows(_ key: String, _ id: String, _ title: String?) -> [RemoteFacetChoice]? {
      value[key]?.arrayValue?.compactMap { row in
        guard let raw = remoteText(row[id]) else { return nil }
        let name = title.flatMap { remoteText(row[$0]) }
        return RemoteFacetChoice(id: raw, title: name ?? raw, count: row["count"]?.intValue)
      }
    }
    return RemoteArtifactFacets(
      total: value["total"]?.intValue,
      spaces: rows("spaces", "space", "title"),
      owners: rows("owners", "user_id", "name"),
      myLabels: rows("my_labels", "tag", nil),
      topics: rows("topics", "topic", nil),
      statusCounts: (value["status"]?.objectValue ?? [:]).compactMapValues(\.intValue))
  }
}

public struct RemoteArtifact: Identifiable, Equatable, Sendable {
  public let id: String
  public let title: String?
  public let headVersion: Int?
  public let readerURL: String?
  public let isSpace: Bool
  public let passwordActive: Bool
  public let offlineCopies: Bool?
  public let raw: JSONValue

  public static func decode(_ value: JSONValue) -> RemoteArtifact? {
    guard let id = remoteText(value["id"]) else { return nil }
    return RemoteArtifact(
      id: id,
      title: remoteText(value["title"]),
      headVersion: value["head_version"]?.intValue,
      readerURL: remoteText(value["url"]),
      isSpace: value["is_space"]?.boolValue ?? false,
      passwordActive: value["password_active"]?.boolValue ?? false,
      offlineCopies: value["offline_copies"]?.boolValue,
      raw: value)
  }
}

public struct RemoteArtifactPage: Identifiable, Equatable, Sendable {
  public let id: String
  public let title: String?
  public let headVersion: Int?
  public let readerURL: String?

  public static func decodeList(_ value: JSONValue) -> [RemoteArtifactPage] {
    (value["data"]?.arrayValue ?? []).compactMap { raw in
      guard let id = remoteText(raw["id"]), raw["kind"]?.stringValue != "home",
        raw["trashed_at"]?.stringValue == nil
      else { return nil }
      return RemoteArtifactPage(
        id: id, title: remoteText(raw["title"]), headVersion: raw["head_version"]?.intValue,
        readerURL: remoteText(raw["reader_url"]))
    }
  }
}

public struct RemoteArtifactVersion: Identifiable, Equatable, Sendable {
  public let number: Int
  public let state: String?
  public let title: String?
  public let note: String?
  public let authorName: String?
  public let createdAt: String?

  public var id: Int { number }
  public var isLive: Bool { (state ?? "live") == "live" }
}

public struct RemoteArtifactVersions: Equatable, Sendable {
  public let versions: [RemoteArtifactVersion]
  public let headVersion: Int?
  public let readerVersion: Int?

  public static func decode(_ value: JSONValue) -> RemoteArtifactVersions {
    let versions = (value["data"]?.arrayValue ?? []).compactMap { row -> RemoteArtifactVersion? in
      guard let number = row["number"]?.intValue else { return nil }
      return RemoteArtifactVersion(
        number: number, state: remoteText(row["state"]), title: remoteText(row["title"]),
        note: remoteText(row["note"]), authorName: remoteText(row["author_name"]),
        createdAt: remoteText(row["created_at"]))
    }
    return RemoteArtifactVersions(
      versions: versions, headVersion: value["head_version"]?.intValue,
      readerVersion: value["reader_version"]?.intValue)
  }
}

public struct RemoteSpaceItem: Identifiable, Equatable, Sendable {
  public let id: String
  public let title: String?
  public let summary: String?
  public let coverPath: String?
  public let updatedAt: String?
  public let locked: Bool
  public let requestAccessURL: String?

  public static func decode(_ value: JSONValue) -> RemoteSpaceItem? {
    guard let id = remoteText(value["id"]) else { return nil }
    let locked = value["locked"]?.boolValue ?? false
    let hasCover = !locked && remoteText(value["cover_url"]) != nil
    return RemoteSpaceItem(
      id: id,
      title: remoteText(value["title"]),
      summary: locked ? nil : remoteText(value["summary"]),
      coverPath: hasCover
        ? RemoteCover.path(id, version: RemoteCover.version(value["thumb"]) ?? remoteText(value["updated_at"]))
        : nil,
      updatedAt: remoteText(value["updated_at"]),
      locked: locked,
      requestAccessURL: locked ? remoteText(value["request_access_url"]) : nil)
  }
}

public struct RemoteSpaceGroup: Identifiable, Equatable, Sendable {
  public let label: String?
  public var items: [RemoteSpaceItem]

  public var id: String { label.map { "label:\($0)" } ?? "unlabelled" }
}

public struct RemoteSpaceIndex: Equatable, Sendable {
  public let title: String?
  public let homeMode: String?
  public let groups: [RemoteSpaceGroup]
  public let nextOffset: Int?

  public static func decode(_ value: JSONValue) -> RemoteSpaceIndex? {
    guard let raw = value["groups"]?.arrayValue else { return nil }
    let groups = raw.map { group in
      RemoteSpaceGroup(
        label: remoteText(group["label"]),
        items: (group["items"]?.arrayValue ?? []).compactMap(RemoteSpaceItem.decode))
    }
    return RemoteSpaceIndex(
      title: remoteText(value["title"]), homeMode: value["home_mode"]?.stringValue,
      groups: appending(groups, to: []), nextOffset: value["next_offset"]?.intValue)
  }

  public static func appending(_ groups: [RemoteSpaceGroup], to existing: [RemoteSpaceGroup]) -> [RemoteSpaceGroup] {
    var out = existing
    var known = Set(existing.flatMap { $0.items.map(\.id) })
    for group in groups {
      let fresh = group.items.filter { known.insert($0.id).inserted }
      guard !fresh.isEmpty else { continue }
      if let index = out.firstIndex(where: { $0.label == group.label }) {
        out[index].items += fresh
      } else {
        out.append(RemoteSpaceGroup(label: group.label, items: fresh))
      }
    }
    return out
  }

  public static func isUnavailable(_ error: AgnesRESTError) -> Bool {
    guard case .notFound(let code) = error else { return false }
    return code == "artifact_knowledge_spaces_disabled" || code == "artifact_space_reader_disabled"
  }
}

public enum RemoteCover {
  public static let width = 480

  public static func version(_ thumb: JSONValue?) -> String? {
    guard let shas = thumb?["sha"]?.objectValue, !shas.isEmpty else { return nil }
    let widest = shas.keys.max { (Int($0) ?? 0) < (Int($1) ?? 0) }
    return remoteText(shas[String(width)] ?? widest.flatMap { shas[$0] })
  }

  public static func path(_ artifactID: String, version: String? = nil) -> String {
    let base = "/api/artifacts/\(AgnesRESTClient.segment(artifactID))/cover?w=\(width)"
    guard let version, let encoded = version.addingPercentEncoding(withAllowedCharacters: .alphanumerics) else {
      return base
    }
    return base + "&v=" + encoded
  }
}

public enum RemoteEmbedPurpose: String, Sendable {
  case view
  case embed
}

public struct RemoteEmbedCode: Equatable, Sendable {
  public let code: String
  public let purpose: RemoteEmbedPurpose
}

public enum RemoteCommentStatus: String, Equatable, Sendable, CaseIterable {
  case open
  case addressed
  case dismissed
}

public struct RemoteCommentReply: Identifiable, Equatable, Sendable {
  public let id: String
  public let body: String
  public let authorName: String?
  public let createdAt: String?

  public static func decode(_ value: JSONValue) -> RemoteCommentReply? {
    guard let id = remoteText(value["id"]) else { return nil }
    return RemoteCommentReply(
      id: id, body: value["body"]?.stringValue ?? "", authorName: remoteText(value["author_name"]),
      createdAt: remoteText(value["created_at"]))
  }
}

public struct RemoteCommentThread: Identifiable, Equatable, Sendable {
  public let id: String
  public let pageID: String?
  public let version: Int?
  public let quote: String?
  public let prefix: String
  public let suffix: String
  public let body: String
  public let authorName: String?
  public let createdAt: String?
  public let status: RemoteCommentStatus?
  public let mine: Bool
  public let stale: Bool
  public let origin: String?
  public let replies: [RemoteCommentReply]

  public var isPassage: Bool { quote != nil }
  public var anchor: PassageAnchor? { quote.map { PassageAnchor(exact: $0, prefix: prefix, suffix: suffix) } }

  public static func decode(_ value: JSONValue) -> RemoteCommentThread? {
    guard let id = remoteText(value["id"]) else { return nil }
    let passage = value["selector"]?.objectValue != nil || value["kind"]?.stringValue == "passage"
    return RemoteCommentThread(
      id: id,
      pageID: remoteText(value["page_id"]),
      version: value["version_number"]?.intValue,
      quote: passage ? value["selector"]?["exact"]?.stringValue ?? "" : nil,
      prefix: value["selector"]?["prefix"]?.stringValue ?? "",
      suffix: value["selector"]?["suffix"]?.stringValue ?? "",
      body: value["body"]?.stringValue ?? "",
      authorName: remoteText(value["author_name"]),
      createdAt: remoteText(value["created_at"]),
      status: value["status"]?.stringValue.flatMap(RemoteCommentStatus.init(rawValue:)),
      mine: value["mine"]?.boolValue ?? false,
      stale: value["anchor_stale"]?.boolValue ?? false,
      origin: remoteText(value["origin"]),
      replies: (value["replies"]?.arrayValue ?? []).compactMap(RemoteCommentReply.decode))
  }
}

public struct RemoteCommentListing: Equatable, Sendable {
  public let threads: [RemoteCommentThread]
  public let seesEveryone: Bool
  public let mayComment: Bool
  public let mayModerate: Bool

  public var openCount: Int { threads.filter { ($0.status ?? .open) == .open }.count }

  public static func decode(_ value: JSONValue) -> RemoteCommentListing? {
    guard let rows = value["data"]?.arrayValue else { return nil }
    return RemoteCommentListing(
      threads: rows.compactMap(RemoteCommentThread.decode).filter { $0.origin == nil || $0.origin == "comment" }
        .reversed(),
      seesEveryone: value["scope"]?.stringValue == "all",
      mayComment: value["may_comment"]?.boolValue ?? false,
      mayModerate: value["may_moderate"]?.boolValue ?? false)
  }
}

public struct RemoteArtifactsPageData: Equatable, Sendable {
  public let readerOrigin: InstanceOrigin?
  public let spaceReaderEnabled: Bool?

  public static func decode(_ value: JSONValue) -> RemoteArtifactsPageData {
    var reader: InstanceOrigin?
    if let raw = remoteText(value["origin"]), case .success(let origin) = InstanceOrigin.parse(raw) {
      reader = origin
    }
    return RemoteArtifactsPageData(readerOrigin: reader, spaceReaderEnabled: value["space_reader_enabled"]?.boolValue)
  }
}

public struct RemoteNeedsYouCount: Equatable, Sendable {
  public let needsYou: Int
  public let needsYouNew: Int?
  public let badge: Int?

  public static func decode(_ value: JSONValue) -> RemoteNeedsYouCount? {
    guard let needsYou = value["needs_you"]?.intValue else { return nil }
    return RemoteNeedsYouCount(
      needsYou: max(needsYou, 0), needsYouNew: value["needs_you_new"]?.intValue,
      badge: value["needs_you_badge"]?.intValue)
  }
}

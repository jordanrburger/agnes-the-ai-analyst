import AgnesCore
import Foundation

enum ListScope: String, CaseIterable, Identifiable, Sendable {
  case all
  case mine
  case shared

  var id: String { rawValue }

  var title: String {
    switch self {
    case .all: PhoneText.scopeAll
    case .mine: PhoneText.scopeMine
    case .shared: PhoneText.scopeShared
    }
  }
}

struct SearchSection: Equatable, Sendable {
  let heading: String
  let pageTitle: String?
  var pageID: String?
}

struct ArtifactSummary: Identifiable, Equatable, Sendable {
  let id: String
  let title: String
  let ownerName: String?
  let updatedAt: String?
  let coverURL: String?
  let isSpace: Bool
  let snippet: String?
  let section: SearchSection?
  var isFinal = false
  var labels: [String] = []
  var memberCount: Int?
  var sentToMe = true

  static let everyone = "everyone"
  static let shownLabels = 2

  var isSearchHit: Bool { snippet != nil || section != nil }

  var route: ScreenRoute {
    let route = ArtifactRoute(id: id, title: title, pageID: section?.pageID)
    return isSpace && route.pageID == nil ? .space(route) : .artifact(route)
  }

  static func decode(_ value: JSONValue) -> ArtifactSummary? {
    guard let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    let section = value["best_section"].flatMap { raw -> SearchSection? in
      let heading = raw["heading"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
      let pageTitle = nonEmpty(raw["page_title"]?.stringValue)
      let pageID = nonEmpty(raw["page_id"]?.stringValue)
      guard !heading.isEmpty || pageTitle != nil || pageID != nil else { return nil }
      return SearchSection(heading: heading, pageTitle: pageTitle, pageID: pageID)
    }
    let topics = strings(value["all_topics"]).isEmpty ? strings(value["head_topics"]) : strings(value["all_topics"])
    return ArtifactSummary(
      id: id,
      title: nonEmpty(value["title"]?.stringValue) ?? PhoneText.untitled,
      ownerName: nonEmpty(value["owner_name"]?.stringValue) ?? nonEmpty(value["owner_email"]?.stringValue),
      updatedAt: nonEmpty(value["effective_updated_at"]?.stringValue) ?? nonEmpty(value["updated_at"]?.stringValue)
        ?? nonEmpty(value["created_at"]?.stringValue),
      coverURL: nonEmpty(value["cover_url"]?.stringValue),
      isSpace: value["is_space"]?.boolValue ?? false,
      snippet: nonEmpty(value["search_snippet"]?.stringValue),
      section: section,
      isFinal: value["status"]?.stringValue == "final",
      labels: labels(mine: strings(value["my_tags"]), topics: topics),
      memberCount: value["space_member_count"]?.intValue,
      sentToMe: (value["shared_directly"] == nil && value["via_group_ids"] == nil)
        || value["shared_directly"]?.boolValue == true
        || strings(value["via_group_ids"]).contains { $0 != everyone })
  }

  static func labels(mine: [String], topics: [String]) -> [String] {
    var seen: Set<String> = []
    return (mine + topics).filter { seen.insert($0.lowercased()).inserted }.prefix(shownLabels).map { $0 }
  }
}

struct ArtifactListPage: Equatable, Sendable {
  let rows: [ArtifactSummary]
  let total: Int
  let received: Int
  var degraded = false
  var partial = false

  static func decode(_ value: JSONValue) -> ArtifactListPage {
    let raw = value["data"]?.arrayValue ?? []
    let rows = raw.compactMap(ArtifactSummary.decode)
    return ArtifactListPage(
      rows: rows, total: value["total"]?.intValue ?? rows.count, received: raw.count,
      degraded: value["search_mode"]?.stringValue == "degraded", partial: value["partial"]?.boolValue ?? false)
  }
}

struct ArtifactInfo: Equatable, Sendable {
  let id: String
  let title: String
  let headVersion: Int?
  let readerURL: String?
  var passwordActive = false
  var offlineCopies: Bool?

  static func decode(_ value: JSONValue) -> ArtifactInfo? {
    guard let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    return ArtifactInfo(
      id: id,
      title: nonEmpty(value["title"]?.stringValue) ?? PhoneText.untitled,
      headVersion: value["head_version"]?.intValue,
      readerURL: nonEmpty(value["url"]?.stringValue),
      passwordActive: value["password_active"]?.boolValue ?? false,
      offlineCopies: value["offline_copies"]?.boolValue)
  }
}

struct ArtifactPageInfo: Identifiable, Equatable, Sendable {
  let id: String
  let title: String
  let headVersion: Int?
  let readerURL: String?

  static func decodeList(_ value: JSONValue) -> [ArtifactPageInfo] {
    (value["data"]?.arrayValue ?? []).compactMap { raw in
      guard let id = raw["id"]?.stringValue, !id.isEmpty,
        raw["kind"]?.stringValue != "home",
        raw["trashed_at"]?.stringValue == nil
      else { return nil }
      return ArtifactPageInfo(
        id: id,
        title: nonEmpty(raw["title"]?.stringValue) ?? PhoneText.untitled,
        headVersion: raw["head_version"]?.intValue,
        readerURL: nonEmpty(raw["reader_url"]?.stringValue))
    }
  }
}

struct SpaceIndexItem: Identifiable, Codable, Equatable, Sendable {
  let id: String
  let title: String
  let summary: String?
  let coverURL: String?
  let updatedAt: String?
  let locked: Bool
  let requestAccessURL: String?

  static func decode(_ value: JSONValue) -> SpaceIndexItem? {
    guard let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    let locked = value["locked"]?.boolValue ?? false
    return SpaceIndexItem(
      id: id,
      title: nonEmpty(value["title"]?.stringValue) ?? PhoneText.untitled,
      summary: locked ? nil : nonEmpty(value["summary"]?.stringValue),
      coverURL: locked || nonEmpty(value["cover_url"]?.stringValue) == nil
        ? nil
        : coverPath(
          id, version: coverVersion(value["thumb"]) ?? nonEmpty(value["updated_at"]?.stringValue)),
      updatedAt: nonEmpty(value["updated_at"]?.stringValue),
      locked: locked,
      requestAccessURL: locked ? nonEmpty(value["request_access_url"]?.stringValue) : nil)
  }

  static func coverVersion(_ thumb: JSONValue?) -> String? {
    guard let shas = thumb?["sha"]?.objectValue, !shas.isEmpty else { return nil }
    let widest = shas.keys.max { (Int($0) ?? 0) < (Int($1) ?? 0) }
    return (shas["480"] ?? widest.flatMap { shas[$0] })?.stringValue.flatMap { $0.isEmpty ? nil : $0 }
  }

  static func coverPath(_ id: String, version: String? = nil) -> String {
    let base = "/api/artifacts/\(AgnesAPI.segment(id))/cover?w=480"
    guard let version, let encoded = version.addingPercentEncoding(withAllowedCharacters: .alphanumerics) else {
      return base
    }
    return base + "&v=" + encoded
  }
}

struct SpaceIndexGroup: Identifiable, Codable, Equatable, Sendable {
  let label: String?
  var items: [SpaceIndexItem]

  var id: String { label.map { "label:\($0)" } ?? "unlabelled" }
}

struct SpaceIndexPage: Equatable, Sendable {
  let title: String
  let homeMode: String?
  let groups: [SpaceIndexGroup]
  let nextOffset: Int?

  static func decode(_ value: JSONValue) -> SpaceIndexPage? {
    guard let raw = value["groups"]?.arrayValue else { return nil }
    let groups = raw.compactMap { group -> SpaceIndexGroup? in
      let items = (group["items"]?.arrayValue ?? []).compactMap(SpaceIndexItem.decode)
      return SpaceIndexGroup(label: nonEmpty(group["label"]?.stringValue), items: items)
    }
    return SpaceIndexPage(
      title: nonEmpty(value["title"]?.stringValue) ?? PhoneText.untitled,
      homeMode: value["home_mode"]?.stringValue,
      groups: SpaceIndexPage.appending(groups, to: []),
      nextOffset: value["next_offset"]?.intValue)
  }

  static func appending(_ groups: [SpaceIndexGroup], to existing: [SpaceIndexGroup]) -> [SpaceIndexGroup] {
    var out = existing
    var known = Set(existing.flatMap { $0.items.map(\.id) })
    for group in groups {
      let fresh = group.items.filter { known.insert($0.id).inserted }
      guard !fresh.isEmpty else { continue }
      if let index = out.firstIndex(where: { $0.label == group.label }) {
        out[index].items += fresh
      } else {
        out.append(SpaceIndexGroup(label: group.label, items: fresh))
      }
    }
    return out
  }
}

enum EmbedPurpose: String, Sendable {
  case view
  case embed
}

struct EmbedCode: Equatable, Sendable {
  let code: String
  let purpose: EmbedPurpose
}

struct DataAppSummary: Identifiable, Equatable, Sendable {
  let id: String
  let name: String
  let description: String?
  let ownerName: String?
  let stateLabel: String?
  let reachable: Bool
  let url: String?
  let coverURL: String?

  static func decode(_ value: JSONValue) -> DataAppSummary? {
    guard let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    let slug = nonEmpty(value["slug"]?.stringValue)
    let kind = value["kind"]?.stringValue
    let url = kind == "linked" ? nonEmpty(value["external_url"]?.stringValue) ?? nonEmpty(value["url"]?.stringValue)
      : nonEmpty(value["url"]?.stringValue)
    return DataAppSummary(
      id: id,
      name: nonEmpty(value["name"]?.stringValue) ?? slug ?? PhoneText.untitled,
      description: nonEmpty(value["effective_description"]?.stringValue) ?? nonEmpty(value["description"]?.stringValue),
      ownerName: nonEmpty(value["owner_name"]?.stringValue) ?? nonEmpty(value["owner_email"]?.stringValue),
      stateLabel: nonEmpty(value["state_label"]?.stringValue) ?? nonEmpty(value["state"]?.stringValue),
      reachable: value["reachable"]?.boolValue ?? false,
      url: url,
      coverURL: nonEmpty(value["cover_url"]?.stringValue))
  }
}

private func strings(_ value: JSONValue?) -> [String] {
  (value?.arrayValue ?? []).compactMap { nonEmpty($0.stringValue) }
}

private func nonEmpty(_ value: String?) -> String? {
  guard let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else { return nil }
  return trimmed
}

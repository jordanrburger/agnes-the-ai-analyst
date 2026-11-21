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

  static func decode(_ value: JSONValue) -> ArtifactSummary? {
    guard let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    let section = value["best_section"].flatMap { raw -> SearchSection? in
      let heading = raw["heading"]?.stringValue?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
      let pageTitle = nonEmpty(raw["page_title"]?.stringValue)
      guard !heading.isEmpty || pageTitle != nil else { return nil }
      return SearchSection(heading: heading, pageTitle: pageTitle)
    }
    return ArtifactSummary(
      id: id,
      title: nonEmpty(value["title"]?.stringValue) ?? PhoneText.untitled,
      ownerName: nonEmpty(value["owner_name"]?.stringValue) ?? nonEmpty(value["owner_email"]?.stringValue),
      updatedAt: nonEmpty(value["effective_updated_at"]?.stringValue) ?? nonEmpty(value["updated_at"]?.stringValue)
        ?? nonEmpty(value["created_at"]?.stringValue),
      coverURL: nonEmpty(value["cover_url"]?.stringValue),
      isSpace: value["is_space"]?.boolValue ?? false,
      snippet: nonEmpty(value["search_snippet"]?.stringValue),
      section: section)
  }
}

struct ArtifactListPage: Equatable, Sendable {
  let rows: [ArtifactSummary]
  let total: Int
  let received: Int

  static func decode(_ value: JSONValue) -> ArtifactListPage {
    let raw = value["data"]?.arrayValue ?? []
    let rows = raw.compactMap(ArtifactSummary.decode)
    return ArtifactListPage(rows: rows, total: value["total"]?.intValue ?? rows.count, received: raw.count)
  }
}

struct ArtifactInfo: Equatable, Sendable {
  let id: String
  let title: String
  let headVersion: Int?
  let readerURL: String?
  var passwordActive = false

  static func decode(_ value: JSONValue) -> ArtifactInfo? {
    guard let id = value["id"]?.stringValue, !id.isEmpty else { return nil }
    return ArtifactInfo(
      id: id,
      title: nonEmpty(value["title"]?.stringValue) ?? PhoneText.untitled,
      headVersion: value["head_version"]?.intValue,
      readerURL: nonEmpty(value["url"]?.stringValue),
      passwordActive: value["password_active"]?.boolValue ?? false)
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

private func nonEmpty(_ value: String?) -> String? {
  guard let trimmed = value?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else { return nil }
  return trimmed
}

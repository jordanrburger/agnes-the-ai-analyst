import AgnesCore
import Foundation

enum OfflineRefusal: String, Codable, Error, Equatable, Sendable {
  case turnedOff
  case lessComplete
  case notOffered
  case password
  case liveData
  case sheet
  case space
  case trashed
  case expired
  case noVersion
  case unknownServer
  case changed
  case superseded
  case reader
  case credential
  case tooLarge
  case noPasscode
  case noSpace
  case storage
  case protection
  case offline
  case busy
  case denied
  case metered
  case budget
}

enum OfflineFailure: Error, Equatable {
  case refused(OfflineRefusal)
  case unauthorized
  case denied
  case rateLimited(Int?)
  case unavailable
  case unreadable
  case closed

  static func of(_ error: Error) -> OfflineFailure {
    switch error {
    case let failure as OfflineFailure: failure
    case let refusal as OfflineRefusal: .refused(refusal)
    case APIError.rateLimited(let seconds): .rateLimited(seconds)
    case APIError.server(let status, _, _): status >= 500 || status == 408 ? .unavailable : .unreadable
    case APIError.invalidResponse, APIError.unauthorized: .unreadable
    case is CancellationError, URLError.cancelled: .closed
    case is APIError, is URLError: .unavailable
    default: .unavailable
    }
  }

  static func of(status: Int, body: Data, retryAfter: String?, sameOrigin: Bool) -> OfflineFailure {
    switch status {
    case 429:
      return .rateLimited(retryAfter.flatMap { Int($0.trimmingCharacters(in: .whitespaces)) })
    case 408, 500...:
      return .unavailable
    case 401, 403, 404:
      guard sameOrigin, let detail = (try? JSONDecoder().decode(JSONValue.self, from: body))?["detail"] else {
        return .unreadable
      }
      if status == 401 { return detail.isNull ? .unreadable : .unauthorized }
      let code = detail["error"]?.stringValue ?? detail["code"]?.stringValue ?? ""
      return code.isEmpty ? .unreadable : .denied
    default:
      return .unreadable
    }
  }

  var isRateLimit: Bool {
    if case .rateLimited = self { return true }
    return false
  }

  var refusal: OfflineRefusal? {
    switch self {
    case .refused(let refusal): refusal
    case .unauthorized, .closed: nil
    case .denied: .denied
    case .rateLimited: .busy
    case .unavailable: .offline
    case .unreadable: .unknownServer
    }
  }
}

struct OfflineFacts: Codable, Equatable, Sendable {
  let artifactID: String
  let title: String
  let readerURL: String
  let shareID: String
  let shareGeneration: Int
  let passwordActive: Bool
  let passwordEpoch: Int
  let dataMode: String
  let contentKind: String
  let status: String
  let expiresAt: Date?
  let headVersion: Int?

  static let dataModes: Set<String> = ["none", "shared", "viewer"]
  static let contentKinds: Set<String> = ["document", "sheet"]
  static let statuses: Set<String> = ["draft", "final", "trashed"]

  static func decode(_ value: JSONValue, requested: String) throws -> OfflineFacts {
    guard value["id"]?.stringValue == requested,
      let title = value["title"]?.stringValue,
      let readerURL = value["url"]?.stringValue,
      let shareID = value["share_id"]?.stringValue, ArtifactLink.isToken(shareID),
      ReaderOrigin.home(readerURL, shareID: shareID) != nil,
      let shareGeneration = value["share_generation"]?.intValue,
      let passwordActive = value["password_active"]?.boolValue,
      let passwordEpoch = value["password_epoch"]?.intValue,
      let dataMode = value["data_mode"]?.stringValue, dataModes.contains(dataMode),
      let contentKind = value["content_kind"]?.stringValue, contentKinds.contains(contentKind),
      let status = value["status"]?.stringValue, statuses.contains(status),
      let expires = value["expires_at"], let head = value["head_version"]
    else { throw OfflineFailure.unreadable }
    var expiresAt: Date?
    if !expires.isNull {
      guard let raw = expires.stringValue, let date = RelativeStamp.parse(raw) else { throw OfflineFailure.unreadable }
      expiresAt = date
    }
    var headVersion: Int?
    if !head.isNull {
      guard let number = head.intValue, number > 0 else { throw OfflineFailure.unreadable }
      headVersion = number
    }
    return OfflineFacts(
      artifactID: requested, title: title.isEmpty ? PhoneText.untitled : title, readerURL: readerURL, shareID: shareID,
      shareGeneration: shareGeneration, passwordActive: passwordActive, passwordEpoch: passwordEpoch,
      dataMode: dataMode, contentKind: contentKind, status: status, expiresAt: expiresAt, headVersion: headVersion)
  }

  func refusal(now: Date) -> OfflineRefusal? {
    if status == "trashed" { return .trashed }
    if passwordActive { return .password }
    if dataMode != "none" { return .liveData }
    if contentKind != "document" { return .sheet }
    if let expiresAt, expiresAt <= now { return .expired }
    if headVersion == nil { return .noVersion }
    return nil
  }

  func sameSharing(as other: OfflineFacts) -> Bool {
    shareID == other.shareID && shareGeneration == other.shareGeneration && passwordEpoch == other.passwordEpoch
      && readerURL == other.readerURL
  }
}

struct OfflineListed: Equatable, Sendable {
  let artifactID: String
  let openedAt: Date
}

struct OfflineRecentList: Equatable, Sendable {
  static let limit = 100
  static let bytes = 2 * 1024 * 1024

  let items: [OfflineListed]
  var serverTime: Date?

  static func decode(_ value: JSONValue) throws -> OfflineRecentList {
    guard let rows = value["items"]?.arrayValue else { throw OfflineFailure.unreadable }
    var seen: Set<String> = []
    let items = rows.prefix(limit).compactMap { row -> OfflineListed? in
      guard let id = row["artifact_id"]?.stringValue, ArtifactLink.isToken(id), row["accessible"]?.boolValue == true,
        let opened = row["last_opened_at"]?.stringValue.flatMap(RelativeStamp.parse), seen.insert(id).inserted
      else { return nil }
      if let mode = row["data_mode"]?.stringValue, mode != "none" { return nil }
      if let kind = row["content_kind"]?.stringValue, kind != "document" { return nil }
      if row["status"]?.stringValue == "trashed" { return nil }
      return OfflineListed(artifactID: id, openedAt: opened)
    }
    return OfflineRecentList(items: items)
  }
}

struct OfflineTerms: Equatable, Sendable {
  let facts: OfflineFacts
  let offered: Bool
  var serverTime: Date?

  static func time(_ header: String?) -> Date? {
    guard let header else { return nil }
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = TimeZone(secondsFromGMT: 0)
    formatter.dateFormat = "EEE, dd MMM yyyy HH:mm:ss 'GMT'"
    return formatter.date(from: header)
  }

  static func decode(_ value: JSONValue, requested: String) throws -> OfflineTerms {
    let offered = value["offline_copies"]?.boolValue
    if value["id"]?.stringValue == requested, offered == false { throw OfflineFailure.refused(.turnedOff) }
    return OfflineTerms(facts: try OfflineFacts.decode(value, requested: requested), offered: offered == true)
  }
}

struct OfflinePageList: Equatable, Sendable {
  var homeID: String?
  var pages: [OfflinePageRef]

  static func decode(_ value: JSONValue) throws -> OfflinePageList {
    let home = value["data"]?.arrayValue?.first { $0["kind"]?.stringValue == "home" }?["canonical_id"]?.stringValue
    return OfflinePageList(
      homeID: home.flatMap { ArtifactLink.isToken($0) ? $0 : nil }, pages: try OfflinePageRef.decodeList(value))
  }
}

struct OfflinePageRef: Equatable, Sendable {
  let id: String
  let title: String
  let version: Int
  let savable: Bool

  private static let savableSources: Set<String> = ["markdown", "html"]

  static func decodeList(_ value: JSONValue) throws -> [OfflinePageRef] {
    guard let rows = value["data"]?.arrayValue else { throw OfflineFailure.unreadable }
    return try rows.compactMap { row in
      guard let id = row["id"]?.stringValue, let kind = row["kind"]?.stringValue, let trashed = row["trashed_at"],
        let head = row["head_version"], let source = row["source_type"]?.stringValue,
        kind == "home" || kind == "page", source == "sheet" || savableSources.contains(source)
      else { throw OfflineFailure.unreadable }
      guard kind == "page", trashed.isNull, !head.isNull else { return nil }
      guard ArtifactLink.isToken(id), let version = head.intValue, version > 0 else { throw OfflineFailure.unreadable }
      return OfflinePageRef(
        id: id, title: row["title"]?.stringValue ?? PhoneText.untitled, version: version,
        savable: savableSources.contains(source))
    }
  }
}

extension ReaderOrigin {
  static func home(_ readerURL: String, shareID: String) -> URL? {
    guard let components = URLComponents(string: readerURL), components.scheme?.lowercased() == "https",
      let host = components.host, !host.isEmpty, components.percentEncodedUser == nil,
      components.percentEncodedPassword == nil, components.percentEncodedQuery == nil,
      components.percentEncodedFragment == nil
    else { return nil }
    var path = components.percentEncodedPath
    if path.hasSuffix("/") { path.removeLast() }
    guard path == "/p/\(shareID)" else { return nil }
    var origin = URLComponents()
    origin.scheme = "https"
    origin.host = host.lowercased()
    origin.port = components.port == 443 ? nil : components.port
    return origin.url
  }
}

protocol OfflineBackend: Sendable {
  func offlineRecent() async throws -> OfflineRecentList
  func offlineFacts(id: String) async throws -> OfflineTerms
  func offlinePages(id: String) async throws -> OfflinePageList
  func linkedPage(artifactID: String, ref: String) async throws -> LinkedPage
  func offlineSpace(id: String) async throws -> OfflineSpace?
  func offlineComments(id: String, expensive: Bool) async throws -> CommentListing
  func plainEmbedCode(artifactID: String, version: Int, pageID: String?) async throws -> String
}

import AgnesCore
import Foundation

enum OfflineRefusal: String, Codable, Error, Equatable, Sendable {
  case password
  case liveData
  case sheet
  case space
  case trashed
  case expired
  case noVersion
  case unknownServer
  case changed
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
    case APIError.unauthorized: .unauthorized
    case APIError.server(let status, _, _) where status == 403 || status == 404: .denied
    case APIError.rateLimited(let seconds): .rateLimited(seconds)
    case APIError.invalidResponse: .unreadable
    case is CancellationError, URLError.cancelled: .closed
    case is APIError, is URLError: .unavailable
    default: .unavailable
    }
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

struct OfflinePageRef: Equatable, Sendable {
  let id: String
  let title: String
  let version: Int
  let savable: Bool

  static func decodeList(_ value: JSONValue) throws -> [OfflinePageRef] {
    guard let rows = value["data"]?.arrayValue else { throw OfflineFailure.unreadable }
    return try rows.compactMap { row in
      guard let id = row["id"]?.stringValue, let kind = row["kind"]?.stringValue, let trashed = row["trashed_at"],
        let head = row["head_version"], let source = row["source_type"]?.stringValue,
        kind == "home" || kind == "page"
      else { throw OfflineFailure.unreadable }
      guard kind == "page", trashed.isNull, !head.isNull else { return nil }
      guard ArtifactLink.isToken(id), let version = head.intValue, version > 0 else { throw OfflineFailure.unreadable }
      return OfflinePageRef(
        id: id, title: row["title"]?.stringValue ?? PhoneText.untitled, version: version,
        savable: source == "markdown" || source == "html")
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
  func offlineFacts(id: String) async throws -> OfflineFacts
  func offlinePages(id: String) async throws -> [OfflinePageRef]
  func spaceHomeIsIndex(id: String) async throws -> Bool
  func plainEmbedCode(artifactID: String, version: Int, pageID: String?) async throws -> String
}

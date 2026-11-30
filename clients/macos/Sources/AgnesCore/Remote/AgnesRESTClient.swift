import Foundation

public enum AgnesRESTError: Error, Equatable, Sendable {
  case notSignedIn
  case unauthorized
  case forbidden(code: String?)
  case notFound(code: String?)
  case conflict(code: String?)
  case server(status: Int, code: String?, message: String?)
  case offline(String)
  case tooLarge
  case decoding

  public var code: String? {
    switch self {
    case .forbidden(let code), .notFound(let code), .conflict(let code): code
    case .server(_, let code, _): code
    case .notSignedIn, .unauthorized, .offline, .tooLarge, .decoding: nil
    }
  }

  public var needsSignIn: Bool { self == .notSignedIn || self == .unauthorized }

  public static func from(status: Int, body: Data) -> AgnesRESTError {
    let json = try? JSONDecoder().decode(JSONValue.self, from: body)
    let detail = json?["detail"]
    let code =
      detail?["code"]?.stringValue
      ?? detail?["kind"]?.stringValue
      ?? detail?["error"]?.stringValue
      ?? json?["error"]?.stringValue
      ?? detail?.stringValue
    let message = detail?["message"]?.stringValue ?? json?["message"]?.stringValue ?? detail?.stringValue
    switch status {
    case 401: return .unauthorized
    case 403: return .forbidden(code: code)
    case 404: return .notFound(code: code)
    case 409: return .conflict(code: code)
    default: return .server(status: status, code: code, message: message)
    }
  }
}

public final class AgnesRedirectGuard: NSObject, URLSessionTaskDelegate, Sendable {
  public static let shared = AgnesRedirectGuard()

  public static func redirected(_ request: URLRequest, from source: URL?) -> URLRequest? {
    guard let target = request.url, let source else { return nil }
    if sameOrigin(source, target) { return request }
    guard target.scheme?.lowercased() == "https" else { return nil }
    var stripped = request
    stripped.setValue(nil, forHTTPHeaderField: "Authorization")
    return stripped
  }

  public static func sameOrigin(_ left: URL, _ right: URL) -> Bool {
    left.scheme?.lowercased() == right.scheme?.lowercased()
      && left.host?.lowercased() == right.host?.lowercased()
      && effectivePort(left) == effectivePort(right)
  }

  private static func effectivePort(_ url: URL) -> Int? {
    if let port = url.port { return port }
    switch url.scheme?.lowercased() {
    case "https": return 443
    case "http": return 80
    default: return nil
    }
  }

  public func urlSession(
    _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest
  ) async -> URLRequest? {
    Self.redirected(request, from: response.url ?? task.currentRequest?.url)
  }
}

public struct AgnesRESTClient: Sendable {
  public static let clientHeader = "X-Agnes-Client"
  public static let clientName = "macos"
  public static let defaultTimeout: TimeInterval = 30
  public static let defaultMaxBytes = 16 * 1024 * 1024

  public static let defaultSession: URLSession = {
    let configuration = URLSessionConfiguration.ephemeral
    configuration.httpCookieStorage = nil
    configuration.httpShouldSetCookies = false
    configuration.urlCache = nil
    configuration.urlCredentialStorage = nil
    return URLSession(configuration: configuration)
  }()

  public let account: AgnesAccount
  let tokens: AgnesProfileTokenReader
  let session: URLSession
  let timeout: TimeInterval

  public init(
    account: AgnesAccount, tokens: AgnesProfileTokenReader = .standard(), session: URLSession = defaultSession,
    timeout: TimeInterval = defaultTimeout
  ) {
    self.account = account
    self.tokens = tokens
    self.session = session
    self.timeout = timeout
  }

  public func get(_ path: String, query: [URLQueryItem] = []) async throws -> JSONValue {
    try await send("GET", path, query: query)
  }

  public func post(_ path: String, query: [URLQueryItem] = [], body: JSONValue? = nil) async throws -> JSONValue {
    try await send("POST", path, query: query, body: body)
  }

  public func patch(_ path: String, query: [URLQueryItem] = [], body: JSONValue? = nil) async throws -> JSONValue {
    try await send("PATCH", path, query: query, body: body)
  }

  public func delete(_ path: String, query: [URLQueryItem] = []) async throws -> JSONValue {
    try await send("DELETE", path, query: query)
  }

  public func send(
    _ method: String, _ path: String, query: [URLQueryItem] = [], body: JSONValue? = nil
  ) async throws -> JSONValue {
    guard let url = url(for: path, query: query) else { throw AgnesRESTError.decoding }
    var request = try authorizedRequest(url)
    request.httpMethod = method
    request.setValue("application/json", forHTTPHeaderField: "Accept")
    if let body {
      request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      request.httpBody = try JSONEncoder().encode(body)
    }
    let data = try await perform(request, maxBytes: Self.defaultMaxBytes)
    if data.isEmpty { return .null }
    guard let value = try? JSONDecoder().decode(JSONValue.self, from: data) else {
      throw AgnesRESTError.decoding
    }
    return value
  }

  public func data(
    for path: String, accept: String = "image/*", maxBytes: Int = defaultMaxBytes
  ) async throws -> Data {
    guard let url = resolve(path), AgnesRedirectGuard.sameOrigin(url, originURL) else {
      throw AgnesRESTError.decoding
    }
    var request = try authorizedRequest(url)
    request.httpMethod = "GET"
    request.setValue(accept, forHTTPHeaderField: "Accept")
    return try await perform(request, maxBytes: maxBytes, allowingOtherOrigin: true)
  }

  public func url(for path: String, query: [URLQueryItem] = []) -> URL? {
    guard path.hasPrefix("/"), var components = URLComponents(url: originURL, resolvingAgainstBaseURL: false)
    else { return nil }
    components.percentEncodedPath = path
    components.queryItems = query.isEmpty ? nil : query
    components.percentEncodedQuery = components.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
    return components.url
  }

  public func resolve(_ raw: String) -> URL? {
    guard let url = URL(string: raw, relativeTo: originURL)?.absoluteURL,
      url.user == nil, url.password == nil, url.fragment == nil
    else { return nil }
    return url
  }

  public func isOnServer(_ raw: String) -> Bool {
    resolve(raw).map { AgnesRedirectGuard.sameOrigin($0, originURL) } ?? false
  }

  public static func segment(_ value: String) -> String {
    var allowed = CharacterSet.urlPathAllowed
    allowed.remove(charactersIn: "/")
    return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
  }

  private var originURL: URL {
    account.originURL ?? URL(fileURLWithPath: "/")
  }

  private func authorizedRequest(_ url: URL) throws -> URLRequest {
    let token = try tokens.token(for: account)
    var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
    request.setValue(Self.clientName, forHTTPHeaderField: Self.clientHeader)
    request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
    return request
  }

  private func perform(
    _ request: URLRequest, maxBytes: Int, allowingOtherOrigin: Bool = false
  ) async throws -> Data {
    let data: Data
    let response: URLResponse
    do {
      (data, response) = try await session.data(for: request, delegate: AgnesRedirectGuard.shared)
    } catch {
      if Task.isCancelled || (error as? URLError)?.code == .cancelled { throw CancellationError() }
      throw AgnesRESTError.offline(error.localizedDescription)
    }
    try Task.checkCancellation()
    guard let http = response as? HTTPURLResponse else { throw AgnesRESTError.decoding }
    let landedHere = http.url.map { AgnesRedirectGuard.sameOrigin($0, originURL) } ?? false
    guard (200..<300).contains(http.statusCode) else {
      guard landedHere else { throw AgnesRESTError.server(status: http.statusCode, code: nil, message: nil) }
      throw AgnesRESTError.from(status: http.statusCode, body: data.prefix(64 * 1024))
    }
    guard landedHere || allowingOtherOrigin else { throw AgnesRESTError.decoding }
    guard data.count <= maxBytes else { throw AgnesRESTError.tooLarge }
    return data
  }
}

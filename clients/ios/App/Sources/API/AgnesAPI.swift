import AgnesCore
import Foundation

struct AgentSummary: Identifiable, Equatable, Sendable {
  let id: String
  let slug: String
  let name: String
  let role: String?
  let initials: String
  let isDefault: Bool
  let mine: Bool

  static func decode(_ value: JSONValue) -> AgentSummary? {
    guard let id = value["id"]?.stringValue, !id.isEmpty,
      let slug = value["slug"]?.stringValue, !slug.isEmpty
    else { return nil }
    let name = value["name"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 } ?? slug
    let initials = value["initials"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 } ?? String(name.prefix(1)).uppercased()
    return AgentSummary(
      id: id, slug: slug, name: name,
      role: value["role"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 },
      initials: initials,
      isDefault: value["is_default"]?.boolValue ?? false,
      mine: value["mine"]?.boolValue ?? false)
  }
}

struct HistoryPage: Equatable, Sendable {
  let messages: [ChatHistoryMessage]
  let nextCursor: String?
  let agentPostSeq: Int?
  var parts: [String: [JSONValue]] = [:]
  var extras: [String: JSONValue] = [:]
  var artifacts: JSONValue?

  static func decode(_ value: JSONValue) -> HistoryPage {
    var parts: [String: [JSONValue]] = [:]
    var extras: [String: JSONValue] = [:]
    var newestArtifacts: (createdAt: String, value: JSONValue)?
    let messages = (value["messages"]?.arrayValue ?? []).enumerated().map { index, message in
      let id = message["id"]?.stringValue ?? "history-\(index)"
      if let list = message["parts"]?.arrayValue { parts[id] = list }
      var extra: [String: JSONValue] = [:]
      if let sources = message["sources"], !sources.isNull { extra["sources"] = sources }
      if let files = message["files"], !files.isNull { extra["files"] = files }
      if !extra.isEmpty { extras[id] = .object(extra) }
      if let list = message["artifacts"], list.arrayValue != nil {
        let createdAt = message["created_at"]?.stringValue ?? ""
        if newestArtifacts == nil || createdAt >= newestArtifacts!.createdAt { newestArtifacts = (createdAt, list) }
      }
      return ChatHistoryMessage(
        id: id,
        role: message["role"]?.stringValue ?? "",
        content: message["content"]?.stringValue ?? "",
        toolCalls: message["tool_calls"].flatMap { $0.isNull ? nil : $0 },
        createdAt: message["created_at"]?.stringValue,
        contentTruncated: message["content_truncated"]?.boolValue ?? false)
    }
    return HistoryPage(
      messages: messages,
      nextCursor: value["next_cursor"]?.stringValue,
      agentPostSeq: value["agent_post_seq"]?.intValue,
      parts: parts,
      extras: extras,
      artifacts: newestArtifacts?.value)
  }
}

struct ChatTicket: Equatable, Sendable {
  let socketURL: URL
  let turnInFlight: Bool
}

struct ExchangeResult: Equatable, Sendable {
  let token: String
  let email: String
  let expiresAt: String?
  let tokenID: String
}

struct PushRegistration: Equatable, Sendable {
  let id: String
  let generation: Int
  var alertLevelSupported = false
}

protocol PushBackend: Sendable {
  func registerPushDevice(token: String, environment: String, alertLevel: AlertLevel) async throws -> PushRegistration
  func deletePushDevice(id: String) async throws
}

protocol NeedsYouBackend: Sendable {
  func needsYou(before cursor: String?, limit: Int) async throws -> NeedsYouPage
  func needsYouNewCount() async throws -> Int?
  func markNeedsYouSeen() async throws
  func needsYouNewCountReading() async throws -> NeedsYouCountReading?
}

extension NeedsYouBackend {
  func needsYouNewCountReading() async throws -> NeedsYouCountReading? {
    try await needsYouNewCount().map { NeedsYouCountReading(count: $0) }
  }
}

protocol ConversationBackend: Sendable {
  func history(sessionID: String, cursor: String?, limit: Int) async throws -> HistoryPage
  func ticket(sessionID: String) async throws -> ChatTicket
  func markRead(_ target: AgentThreadTarget, seq: Int) async throws
  func openSocket(url: URL) -> ChatSocket
}

final class RedirectGuard: NSObject, URLSessionTaskDelegate, Sendable {
  static let shared = RedirectGuard()

  static func redirected(_ request: URLRequest, from source: URL?) -> URLRequest? {
    guard let target = request.url, target.scheme?.lowercased() == "https" else { return nil }
    guard let source, sameOrigin(source, target) else {
      var stripped = request
      stripped.setValue(nil, forHTTPHeaderField: "Authorization")
      return stripped
    }
    return request
  }

  static func sameOrigin(_ left: URL, _ right: URL) -> Bool {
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

  func urlSession(
    _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest
  ) async -> URLRequest? {
    Self.redirected(request, from: response.url ?? task.currentRequest?.url)
  }
}

final class SendWitness: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
  private static let unsent: Set<URLError.Code> = [
    .notConnectedToInternet, .cannotFindHost, .dnsLookupFailed, .cannotConnectToHost, .dataNotAllowed,
    .internationalRoamingOff,
  ]
  private let lock = NSLock()
  private var created: URLSessionTask?

  func neverLeft(_ error: Error) -> Bool {
    guard let code = (error as? URLError)?.code, Self.unsent.contains(code) else { return false }
    return lock.withLock { created?.countOfBytesSent == 0 }
  }

  func urlSession(_ session: URLSession, didCreateTask task: URLSessionTask) {
    lock.withLock { created = task }
  }

  func urlSession(
    _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest
  ) async -> URLRequest? {
    RedirectGuard.redirected(request, from: response.url ?? task.currentRequest?.url)
  }
}

final class StayingGuard: NSObject, URLSessionTaskDelegate, Sendable {
  static let shared = StayingGuard()

  func urlSession(
    _ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
    newRequest request: URLRequest
  ) async -> URLRequest? {
    nil
  }
}

struct AgnesAPI: AgentListBackend, ConversationBackend, PushBackend, NeedsYouBackend, PushInboxBackend, CommentsBackend, OfflineBackend, ArtifactsBackend, ApprovalDeciding {
  static let clientHeader = "X-Agnes-Client"
  static let clientName = "iphone"
  static let defaultTimeout: TimeInterval = 30
  static let pushCapabilities = ["structured_v1", "approval_actions_v1"]


  let origin: URL
  let token: String?
  let session: URLSession
  let timeout: TimeInterval
  var onSignal: (@Sendable (ServerSignal, ContinuousClock.Instant) -> Void)?

  init(origin: URL, token: String?, session: URLSession = .shared, timeout: TimeInterval = defaultTimeout) {
    self.origin = origin
    self.token = token
    self.session = session
    self.timeout = timeout
  }

  func agents() async throws -> [AgentSummary] {
    let value = try await send(
      "GET", "/api/v1/agents",
      query: [URLQueryItem(name: "runnable", value: "true"), URLQueryItem(name: "view", value: "picker")])
    return (value["data"]?.arrayValue ?? []).compactMap(AgentSummary.decode)
  }

  func agentConversations() async throws -> [AgentConversationRow] {
    let value = try await send("GET", "/api/v1/agent-conversations")
    return (value.arrayValue ?? []).compactMap(AgentConversationRow.decode)
  }

  func ensureConversation(agentSlug: String) async throws -> String {
    let value = try await send("POST", "/api/v1/agents/\(Self.segment(agentSlug))/conversation")
    guard let id = value["session_id"]?.stringValue, !id.isEmpty else { throw APIError.invalidResponse }
    return id
  }

  func threads(agentSlug: String, pageSize: Int = 200, maxPages: Int = 10) async throws -> [AgentThreadRow] {
    var rows: [AgentThreadRow] = []
    var cursor: String?
    for _ in 0..<maxPages {
      var query = [URLQueryItem(name: "limit", value: String(pageSize))]
      if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
      let value = try await send("GET", "/api/v1/agents/\(Self.segment(agentSlug))/threads", query: query)
      rows += (value["data"]?.arrayValue ?? []).compactMap(AgentThreadRow.decode)
      guard value["has_more"]?.boolValue == true,
        let next = value["next_cursor"]?.stringValue, !next.isEmpty
      else { break }
      cursor = next
    }
    return rows
  }

  func createTopic(agentSlug: String, title: String) async throws -> AgentThreadRow {
    let value = try await send(
      "POST", "/api/v1/agents/\(Self.segment(agentSlug))/topics",
      body: .object(["title": .string(title)]))
    guard let row = AgentThreadRow.decode(value) else { throw APIError.invalidResponse }
    return row
  }

  func markRead(_ target: AgentThreadTarget, seq: Int) async throws {
    let path: String
    switch target {
    case .main(let slug): path = "/api/v1/agents/\(Self.segment(slug))/conversation/read"
    case .topic(let id): path = "/api/v1/agent-threads/\(Self.segment(id))/read"
    }
    _ = try await send("POST", path, body: .object(["seq": .number(Double(seq))]))
  }

  func history(sessionID: String, cursor: String?, limit: Int = 50) async throws -> HistoryPage {
    var query = [
      URLQueryItem(name: "direction", value: "backward"),
      URLQueryItem(name: "limit", value: String(limit)),
    ]
    if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
    let value = try await send("GET", "/api/chat/sessions/\(Self.segment(sessionID))/messages", query: query)
    return HistoryPage.decode(value)
  }

  func openSocket(url: URL) -> ChatSocket {
    ChatSocket(url: url)
  }

  func ticket(sessionID: String) async throws -> ChatTicket {
    let value = try await send("POST", "/api/chat/sessions/\(Self.segment(sessionID))/ticket")
    guard let raw = value["ws_url"]?.stringValue,
      let url = Self.socketURL(raw, origin: origin)
    else { throw APIError.invalidResponse }
    return ChatTicket(socketURL: url, turnInFlight: value["turn_in_flight"]?.boolValue ?? false)
  }

  func exchange(code: String, verifier: String) async throws -> ExchangeResult {
    let value = try await send(
      "POST", "/cli/auth/exchange",
      body: .object([
        "code": .string(code), "code_verifier": .string(verifier), "name": .string("Agnes iPhone"),
      ]))
    guard let token = value["token"]?.stringValue, !token.isEmpty,
      let tokenID = value["token_id"]?.stringValue, !tokenID.isEmpty
    else { throw APIError.invalidResponse }
    return ExchangeResult(
      token: token, email: value["email"]?.stringValue ?? "",
      expiresAt: value["expires_at"]?.stringValue, tokenID: tokenID)
  }

  func artifacts(_ query: ArtifactQuery, offset: Int, limit: Int) async throws -> ArtifactListPage {
    ArtifactListPage.decode(
      try await send("GET", "/api/artifacts", query: query.listItems(offset: offset, limit: limit)))
  }

  func artifactFacets(_ query: ArtifactQuery) async throws -> ArtifactFacets {
    ArtifactFacets.decode(try await send("GET", "/api/artifacts/facets", query: query.facetItems))
  }

  func recentArtifacts(cursor: String?) async throws -> RecentPage {
    do {
      return try RecentPage.decode(try await recentAnswer(cursor: cursor, expensive: true, constrained: true).value)
    } catch {
      throw RecentPage.error(error)
    }
  }

  func spacesOffered() async throws -> Bool? {
    try await send("GET", "/api/page-data/artifacts")["space_reader_enabled"]?.boolValue
  }

  func artifact(id: String) async throws -> ArtifactInfo {
    let value = try await send("GET", "/api/artifacts/\(Self.segment(id))")
    guard let info = ArtifactInfo.decode(value) else { throw APIError.invalidResponse }
    return info
  }

  func artifactByShare(_ shareID: String) async throws -> ArtifactInfo {
    let value = try await send("GET", "/api/artifacts/by-share/\(Self.segment(shareID))")
    guard let info = ArtifactInfo.decode(value) else { throw APIError.invalidResponse }
    return info
  }

  func artifactByWords(_ words: String) async throws -> ArtifactInfo {
    let value = try await send("GET", "/api/artifacts/by-code/\(Self.segment(words))")
    guard let info = ArtifactInfo.decode(value) else { throw APIError.invalidResponse }
    return info
  }

  func artifactPageVersions(id: String, pageID: String) async throws -> [Int] {
    let value = try await send(
      "GET", "/api/artifacts/\(Self.segment(id))/pages/\(Self.segment(pageID))/versions")
    return (value["data"]?.arrayValue ?? []).compactMap { row in
      guard row["state"]?.stringValue ?? "live" == "live" else { return nil }
      return row["number"]?.intValue
    }
  }

  func requireArtifactVersion(id: String, number: Int) async throws {
    let value = try await send("GET", "/api/artifacts/\(Self.segment(id))/versions/\(number)")
    guard value["state"]?.stringValue == "live" else {
      throw APIError.server(status: 404, code: "version_not_found", message: nil)
    }
  }

  func spaceHomeIsIndex(id: String) async throws -> Bool { try await spaceHome(id: id)?.homeMode == "index" }

  func spaceHome(id: String) async throws -> SpaceIndexPage? {
    do {
      return try await spaceIndex(id: id, offset: 0, limit: 1)
    } catch let error as APIError where Self.noSpaceIndex(error) {
      return nil
    }
  }

  func spaceIndex(id: String, offset: Int, limit: Int = 50) async throws -> SpaceIndexPage {
    let value = try await send(
      "GET", "/api/artifacts/\(Self.segment(id))/space-index",
      query: [
        URLQueryItem(name: "limit", value: String(limit)),
        URLQueryItem(name: "offset", value: String(offset)),
        URLQueryItem(name: "include_locked", value: "true"),
      ])
    guard let page = SpaceIndexPage.decode(value) else { throw APIError.invalidResponse }
    return page
  }

  static func noSpaceIndex(_ error: APIError) -> Bool {
    guard case .server(404, let code, let message) = error else { return false }
    switch code {
    case "artifact_knowledge_spaces_disabled", "artifact_space_reader_disabled": return true
    case "not_found": return message == "no such Space"
    default: return false
    }
  }

  func artifactPages(id: String) async throws -> [ArtifactPageInfo] {
    ArtifactPageInfo.decodeList(try await send("GET", "/api/artifacts/\(Self.segment(id))/pages"))
  }

  func linkedPage(artifactID: String, ref: String) async throws -> LinkedPage {
    let value = try await send("GET", "/api/artifacts/\(Self.segment(artifactID))/pages/\(Self.segment(ref))")
    if value["kind"]?.stringValue == "home" { return .home }
    guard let id = value["id"]?.stringValue, !id.isEmpty else { throw APIError.invalidResponse }
    return .page(id)
  }

  func embedCode(artifactID: String, version: Int, pageID: String?) async throws -> EmbedCode {
    do {
      return try await mintEmbedCode(artifactID: artifactID, version: version, pageID: pageID, purpose: .view)
    } catch let error as APIError where Self.viewPurposeRefused(error) {
      return try await mintEmbedCode(artifactID: artifactID, version: version, pageID: pageID, purpose: .embed)
    }
  }

  static func viewPurposeRefused(_ error: APIError) -> Bool {
    guard case .server(let status, let code, _) = error else { return false }
    return status == 422 || (status == 409 && code == "artifact_viewer_disabled")
  }

  func plainEmbedCode(artifactID: String, version: Int, pageID: String?) async throws -> String {
    try await mintEmbedCode(artifactID: artifactID, version: version, pageID: pageID, purpose: .embed).code
  }

  func offlineFacts(id: String) async throws -> OfflineTerms {
    let answer = try await offlineRead("/api/artifacts/\(Self.segment(id))")
    var terms = try OfflineTerms.decode(answer.value, requested: id)
    terms.serverTime = answer.time
    return terms
  }

  func artifactOpened(id: String) async throws {
    _ = try await send("POST", "/api/artifacts/\(Self.segment(id))/opened")
  }

  func offlineRecent() async throws -> OfflineRecentList {
    let answer = try await recentAnswer(cursor: nil, expensive: false, constrained: false)
    var list = try OfflineRecentList.decode(answer.value)
    list.serverTime = answer.time
    return list
  }

  private func recentAnswer(
    cursor: String?, expensive: Bool, constrained: Bool
  ) async throws -> (value: JSONValue, time: Date?) {
    var query = [URLQueryItem(name: "limit", value: String(OfflineRecentList.limit))]
    if let cursor { query.append(URLQueryItem(name: "cursor", value: cursor)) }
    return try await offlineRead(
      "/api/me/recent-artifacts", query: query, limit: OfflineRecentList.bytes, expensive: expensive,
      constrained: constrained, endsList: true)
  }

  func offlinePages(id: String) async throws -> OfflinePageList {
    let value = try await offlineRead(
      "/api/artifacts/\(Self.segment(id))/pages", empty: { code, _ in code == "artifact_knowledge_spaces_disabled" }
    ).value
    return value.isNull ? OfflinePageList(pages: []) : try OfflinePageList.decode(value)
  }

  func offlineComments(id: String, expensive: Bool) async throws -> CommentListing {
    let query = [URLQueryItem(name: "origin", value: "comment"), URLQueryItem(name: "all_pages", value: "true")]
    let value = try await offlineRead(
      Self.commentsPath(id), query: query, limit: OfflineCommentLimits.answer, expensive: expensive
    ).value
    guard ["all", "own"].contains(value["scope"]?.stringValue), value["may_comment"]?.boolValue != nil,
      let listing = CommentListing.decode(value)
    else { throw OfflineFailure.unreadable }
    return listing
  }

  func offlineSpace(id: String) async throws -> OfflineSpace? {
    let query = [
      URLQueryItem(name: "limit", value: String(OfflineSpaceSave.members)),
      URLQueryItem(name: "include_locked", value: "true"),
    ]
    let value = try await offlineRead(
      "/api/artifacts/\(Self.segment(id))/space-index", query: query,
      empty: { Self.noSpaceIndex(.server(status: 404, code: $0, message: $1)) }
    ).value
    if value.isNull { return nil }
    guard let mode = value["home_mode"]?.stringValue, let page = SpaceIndexPage.decode(value) else {
      throw OfflineFailure.unreadable
    }
    return OfflineSpace(
      homeIsIndex: mode == "index",
      index: OfflineSpaceIndex(
        title: page.title,
        groups: page.groups.map { SpaceIndexGroup(label: $0.label, items: $0.items.map(\.stored)) }, more: page.nextOffset != nil))
  }

  private func offlineRead(
    _ path: String, query: [URLQueryItem]? = nil, limit: Int? = nil, expensive: Bool = true,
    constrained: Bool = false, endsList: Bool = false, empty: (String, String?) -> Bool = { _, _ in false }
  ) async throws -> (value: JSONValue, time: Date?) {
    guard var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else {
      throw OfflineFailure.unreadable
    }
    components.percentEncodedPath = path
    components.queryItems = query
    components.percentEncodedQuery = components.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
    guard let url = components.url else { throw OfflineFailure.unreadable }
    var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
    request.setValue(AgnesAPI.clientName, forHTTPHeaderField: AgnesAPI.clientHeader)
    request.setValue("application/json", forHTTPHeaderField: "Accept")
    if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
    let data: Data
    let response: URLResponse
    let started = ContinuousClock.now
    if let limit {
      request.allowsExpensiveNetworkAccess = expensive
      request.allowsConstrainedNetworkAccess = constrained
      (data, response) = try await bounded(request, limit: limit)
    } else {
      (data, response) = try await session.data(for: request, delegate: StayingGuard.shared)
    }
    guard let http = response as? HTTPURLResponse else { throw OfflineFailure.unreadable }
    signal(http, data, started)
    let value = try? JSONDecoder().decode(JSONValue.self, from: data)
    if http.statusCode == 404, let detail = value?["detail"], let code = detail["error"]?.stringValue,
      empty(code, detail["message"]?.stringValue)
    { return (.null, nil) }
    if endsList, [403, 404].contains(http.statusCode), value?["detail"] != nil,
      http.url.map({ RedirectGuard.sameOrigin($0, origin) }) == true
    { throw OfflineFailure.denied }
    guard http.statusCode == 200 else {
      throw OfflineFailure.of(
        status: http.statusCode, body: data, retryAfter: http.value(forHTTPHeaderField: "Retry-After"),
        sameOrigin: http.url.map { RedirectGuard.sameOrigin($0, origin) } ?? false)
    }
    guard let value, !value.isNull else { throw OfflineFailure.unreadable }
    let sameOrigin = http.url.map { RedirectGuard.sameOrigin($0, origin) } ?? false
    return (value, sameOrigin ? OfflineTerms.time(http.value(forHTTPHeaderField: "Date")) : nil)
  }

  private func bounded(_ request: URLRequest, limit: Int) async throws -> (Data, URLResponse) {
    let (bytes, response) = try await session.bytes(for: request, delegate: StayingGuard.shared)
    guard response.expectedContentLength <= Int64(limit) else {
      bytes.task.cancel()
      throw OfflineFailure.refused(.tooLarge)
    }
    var data = Data()
    data.reserveCapacity(max(0, Int(response.expectedContentLength)))
    for try await byte in bytes {
      guard data.count < limit else {
        bytes.task.cancel()
        throw OfflineFailure.refused(.tooLarge)
      }
      data.append(byte)
    }
    return (data, response)
  }

  private func mintEmbedCode(
    artifactID: String, version: Int, pageID: String?, purpose: EmbedPurpose
  ) async throws -> EmbedCode {
    var body: [String: JSONValue] = [
      "versions": .array([.number(Double(version))]), "purpose": .string(purpose.rawValue),
    ]
    if let pageID { body["page_id"] = .string(pageID) }
    let value = try await send(
      "POST", "/api/artifacts/\(Self.segment(artifactID))/embed-codes", body: .object(body))
    guard let code = value["codes"]?[String(version)]?.stringValue, !code.isEmpty else {
      throw APIError.invalidResponse
    }
    return EmbedCode(code: code, purpose: purpose)
  }

  func comments(artifactID: String, pageID: String?) async throws -> CommentListing {
    var query = [URLQueryItem(name: "origin", value: "comment")]
    if let pageID { query.append(URLQueryItem(name: "page_id", value: pageID)) }
    let value = try await send("GET", Self.commentsPath(artifactID), query: query)
    guard let listing = CommentListing.decode(value) else { throw APIError.invalidResponse }
    return listing
  }

  func allComments(artifactID: String) async throws -> CommentListing {
    let query = [URLQueryItem(name: "origin", value: "comment"), URLQueryItem(name: "all_pages", value: "true")]
    let value = try await send("GET", Self.commentsPath(artifactID), query: query)
    guard let listing = CommentListing.decode(value) else { throw APIError.invalidResponse }
    return listing
  }

  func comment(artifactID: String, threadID: String) async throws -> CommentThread {
    let value = try await send("GET", "\(Self.commentsPath(artifactID))/\(Self.segment(threadID))")
    guard let thread = CommentThread.decode(value) else { throw APIError.invalidResponse }
    return thread
  }

  func postComment(_ target: CommentTarget, body: String, mentions: [String]) async throws {
    var fields: [String: JSONValue] = [
      "body": .string(body), "version": .number(Double(target.version)),
    ]
    if let pageID = target.pageID { fields["page_id"] = .string(pageID) }
    if let anchor = target.anchor {
      fields["selector"] = .object([
        "exact": .string(anchor.exact), "prefix": .string(anchor.prefix), "suffix": .string(anchor.suffix),
      ])
    }
    if !mentions.isEmpty { fields["mentions"] = .array(mentions.map(JSONValue.string)) }
    _ = try await send("POST", Self.commentsPath(target.artifactID), body: .object(fields), witness: SendWitness())
  }

  func postReply(artifactID: String, threadID: String, body: String, mentions: [String]) async throws {
    var fields: [String: JSONValue] = ["body": .string(body)]
    if !mentions.isEmpty { fields["mentions"] = .array(mentions.map(JSONValue.string)) }
    _ = try await send(
      "POST", "\(Self.commentsPath(artifactID))/\(Self.segment(threadID))/replies", body: .object(fields),
      witness: SendWitness())
  }

  func setCommentStatus(
    artifactID: String, threadID: String, status: CommentStatus, addressedIn: Int?, note: String?
  ) async throws {
    var fields: [String: JSONValue] = ["status": .string(status.rawValue)]
    if let addressedIn { fields["addressed_in_version"] = .number(Double(addressedIn)) }
    if let note { fields["note"] = .string(note) }
    _ = try await send(
      "PATCH", "\(Self.commentsPath(artifactID))/\(Self.segment(threadID))", body: .object(fields))
  }

  func mentionable(artifactID: String, query: String, threadID: String?) async throws -> [CommentPerson] {
    var items = [URLQueryItem(name: "q", value: query)]
    if let threadID { items.append(URLQueryItem(name: "thread", value: threadID)) }
    let value = try await send("GET", "\(Self.commentsPath(artifactID))/mentionable", query: items)
    return (value["data"]?.arrayValue ?? []).compactMap(CommentPerson.decode)
  }

  func commentHeadVersion(artifactID: String, pageID: String?) async throws -> Int? {
    guard let pageID else { return try await artifact(id: artifactID).headVersion }
    return try await artifactPages(id: artifactID).first { $0.id == pageID }?.headVersion
  }

  func accountID() async throws -> String {
    let value = try await send("GET", "/api/me")
    guard let id = value["account_id"]?.stringValue, !id.isEmpty else { throw APIError.invalidResponse }
    return id
  }

  func takesLaterComments(artifactID: String) async throws -> Bool {
    try await artifact(id: artifactID).offlineCopies == true
  }

  private static func commentsPath(_ artifactID: String) -> String {
    "/api/artifacts/\(segment(artifactID))/comments"
  }

  func dataApps(scope: ListScope, query: String) async throws -> [DataAppSummary] {
    var items = [URLQueryItem(name: "view", value: scope.rawValue)]
    let term = query.trimmingCharacters(in: .whitespacesAndNewlines)
    if !term.isEmpty { items.append(URLQueryItem(name: "q", value: term)) }
    let value = try await send("GET", "/api/data-apps", query: items)
    return (value.arrayValue ?? []).compactMap(DataAppSummary.decode)
  }

  func isOnInstance(_ raw: String) -> Bool {
    resolve(raw).map { RedirectGuard.sameOrigin($0, origin) } ?? false
  }

  func resolve(_ raw: String) -> URL? {
    guard let url = URL(string: raw, relativeTo: origin)?.absoluteURL,
      url.scheme?.lowercased() == "https", url.user == nil, url.password == nil
    else { return nil }
    return url
  }

  func imageData(_ raw: String) async throws -> Data {
    guard let url = resolve(raw), RedirectGuard.sameOrigin(url, origin) else { throw APIError.invalidResponse }
    var request = URLRequest(url: url)
    request.setValue(AgnesAPI.clientName, forHTTPHeaderField: AgnesAPI.clientHeader)
    request.timeoutInterval = timeout
    request.setValue("image/*", forHTTPHeaderField: "Accept")
    if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
    let (data, response): (Data, URLResponse)
    do {
      (data, response) = try await session.data(for: request, delegate: RedirectGuard.shared)
    } catch {
      throw APIError.transport(error.localizedDescription)
    }
    guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse }
    guard (200..<300).contains(http.statusCode) else {
      throw APIError.normalize(status: http.statusCode, body: Data(), retryAfter: nil)
    }
    return data
  }

  func revokeToken(id: String) async throws {
    _ = try await send("DELETE", "/auth/tokens/\(Self.segment(id))")
  }

  func registerPushDevice(token: String, environment: String, alertLevel: AlertLevel) async throws -> PushRegistration {
    let legacy: [String: JSONValue] = ["device_token": .string(token), "environment": .string(environment)]
    var body = legacy
    body["capabilities"] = .array(Self.pushCapabilities.map(JSONValue.string))
    body["alert_level"] = .string(alertLevel.rawValue)
    let value: JSONValue
    do {
      value = try await send("PUT", "/api/v1/me/push-devices", body: .object(body))
    } catch let error as APIError where Self.refusesFields(error) {
      value = try await send("PUT", "/api/v1/me/push-devices", body: .object(legacy))
    }
    guard let id = value["id"]?.stringValue, !id.isEmpty,
      let generation = value["registration_generation"]?.intValue
    else { throw APIError.invalidResponse }
    return PushRegistration(
      id: id, generation: generation, alertLevelSupported: value["alert_level"]?.stringValue != nil)
  }

  static func refusesFields(_ error: APIError) -> Bool {
    guard case .server(let status, _, _) = error else { return false }
    return status == 400 || status == 422
  }

  func notification(id: String) async throws -> NeedsYouItem {
    let value = try await send("GET", "/api/notifications/\(Self.segment(id))")
    guard let item = NeedsYouItem.decode(value) else { throw APIError.invalidResponse }
    return item
  }

  func markNotificationRead(id: String) async throws {
    _ = try await send("POST", "/api/notifications/\(Self.segment(id))/read")
  }

  func reportPushOpened(deliveryID: String) async throws {
    _ = try await send("POST", "/api/v1/me/push-deliveries/opened", body: .object(["delivery_id": .string(deliveryID)]))
  }

  func decideApproval(sessionID: String, requestID: String, decision: ApprovalDecision) async throws -> DecideOutcome {
    do {
      let value = try await send(
        "POST", "/api/v1/sessions/\(Self.segment(sessionID))/approvals/\(Self.segment(requestID))",
        body: .object(["decision": .string(decision.rawValue)]),
        headers: ["Idempotency-Key": "\(requestID):\(decision.rawValue)"])
      return DecideOutcome.of(value)
    } catch APIError.server(409, "idempotency_key_reused", _) {
      return .decidedHere
    }
  }

  func deletePushDevice(id: String) async throws {
    _ = try await send("DELETE", "/api/v1/me/push-devices/\(Self.segment(id))")
  }

  func turnState(sessionID: String) async throws -> String? {
    let value = try await send("GET", "/api/chat/sessions/\(Self.segment(sessionID))/status")
    return value["state"]?.stringValue
  }

  func needsYou(before cursor: String? = nil, limit: Int = 100) async throws -> NeedsYouPage {
    var query = [URLQueryItem(name: "section", value: "needs_you"), URLQueryItem(name: "limit", value: String(limit))]
    if let cursor { query.append(URLQueryItem(name: "before", value: cursor)) }
    return NeedsYouPage.decode(try await send("GET", "/api/notifications", query: query))
  }

  func needsYouNewCount() async throws -> Int? {
    try await needsYouNewCountReading()?.count
  }

  func needsYouNewCountReading() async throws -> NeedsYouCountReading? {
    NeedsYouCount.reading(try await send("GET", "/api/notifications/unread-count"))
  }

  func markNeedsYouSeen() async throws {
    _ = try await send("POST", "/api/notifications/seen")
  }

  func alive() async -> ServerSignal? {
    guard var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else { return nil }
    components.percentEncodedPath = "/api/health"
    guard let url = components.url else { return nil }
    var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: timeout)
    request.setValue("application/json", forHTTPHeaderField: "Accept")
    guard let (data, response) = try? await session.data(for: request, delegate: StayingGuard.shared),
      let http = response as? HTTPURLResponse, isHere(http), http.statusCode < 300 || http.statusCode >= 400
    else { return nil }
    return ServerSignal.of(http, body: data)
  }

  static func isGateway(_ path: String) -> Bool {
    path.hasPrefix("/api/chat/") || (path.hasPrefix("/api/v1/agents/") && path.hasSuffix("/conversation"))
  }

  private func isHere(_ http: HTTPURLResponse) -> Bool {
    http.url.map { RedirectGuard.sameOrigin($0, origin) } ?? false
  }

  private func signal(_ http: HTTPURLResponse, _ data: Data, _ started: ContinuousClock.Instant) {
    if let onSignal, isHere(http) { onSignal(ServerSignal.of(http, body: data), started) }
  }

  func artifactsReaderOrigin() async throws -> URL? {
    let value = try await send("GET", "/api/page-data/artifacts")
    return ReaderOrigin.parse(value["origin"]?.stringValue)
  }

  static func socketURL(_ raw: String, origin: URL) -> URL? {
    guard origin.scheme?.lowercased() == "https",
      let resolved = URL(string: raw, relativeTo: origin)?.absoluteURL,
      var components = URLComponents(url: resolved, resolvingAgainstBaseURL: false),
      components.percentEncodedUser == nil, components.percentEncodedPassword == nil,
      components.fragment == nil,
      components.host?.lowercased() == origin.host?.lowercased(),
      effectivePort(components.port, scheme: components.scheme) == effectivePort(origin.port, scheme: "https"),
      components.percentEncodedPath.hasPrefix("/api/chat/sessions/"),
      let items = components.queryItems, items.count == 1, items[0].name == "ticket",
      let ticket = items[0].value, !ticket.isEmpty
    else { return nil }
    switch components.scheme?.lowercased() {
    case "https", "wss": components.scheme = "wss"
    default: return nil
    }
    if components.port == 443 { components.port = nil }
    components.queryItems = [
      URLQueryItem(name: "ticket", value: ticket), URLQueryItem(name: "last_seq", value: "0"),
    ]
    return components.url
  }

  private static func effectivePort(_ port: Int?, scheme: String?) -> Int? {
    if let port { return port == 443 ? nil : port }
    switch scheme?.lowercased() {
    case "https", "wss": return nil
    default: return -1
    }
  }

  static func segment(_ value: String) -> String {
    var allowed = CharacterSet.urlPathAllowed
    allowed.remove(charactersIn: "/")
    return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
  }

  private func send(
    _ method: String, _ path: String, query: [URLQueryItem] = [], body: JSONValue? = nil, witness: SendWitness? = nil,
    headers: [String: String] = [:]
  ) async throws -> JSONValue {
    guard var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else {
      throw APIError.invalidResponse
    }
    components.percentEncodedPath = path
    components.queryItems = query.isEmpty ? nil : query
    components.percentEncodedQuery = components.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
    guard let url = components.url else { throw APIError.invalidResponse }
    var request = URLRequest(url: url)
    request.setValue(AgnesAPI.clientName, forHTTPHeaderField: AgnesAPI.clientHeader)
    request.httpMethod = method
    request.timeoutInterval = timeout
    request.setValue("application/json", forHTTPHeaderField: "Accept")
    if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
    for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }
    if let body {
      request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      request.httpBody = try JSONEncoder().encode(body)
    }
    let data: Data
    let response: URLResponse
    let started = ContinuousClock.now
    do {
      (data, response) = try await session.data(for: request, delegate: witness ?? RedirectGuard.shared)
    } catch {
      if witness?.neverLeft(error) == true { throw CommentNotSent() }
      throw APIError.transport(error.localizedDescription)
    }
    guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse }
    if !Self.isGateway(path) { signal(http, data, started) }
    guard (200..<300).contains(http.statusCode) else {
      if case .updating = ServerSignal.of(http, body: data) {
        throw APIError.server(status: http.statusCode, code: ServerSignal.code, message: nil)
      }
      throw APIError.normalize(
        status: http.statusCode, body: data, retryAfter: http.value(forHTTPHeaderField: "Retry-After"))
    }
    if data.isEmpty { return .null }
    guard let value = try? JSONDecoder().decode(JSONValue.self, from: data) else {
      throw APIError.invalidResponse
    }
    return value
  }
}

extension AgnesAPI: HomeBackend {
  func monitoringBrief() async throws -> JSONValue {
    try await send("GET", "/api/v1/monitoring/brief", query: [URLQueryItem(name: "client_id", value: HomeModel.clientID)])
  }

  func recordDeliveries(_ findings: [FindingLine]) async throws {
    guard !findings.isEmpty else { return }
    let entries = findings.map { finding in
      JSONValue.object([
        "finding_id": .string(finding.id), "attention_revision": .number(Double(finding.attentionRevision)),
      ])
    }
    _ = try await send(
      "POST", "/api/v1/monitoring/deliveries",
      body: .object(["client_id": .string(HomeModel.clientID), "findings": .array(entries)]))
  }

  func homePins() async throws -> JSONValue {
    try await send("GET", "/api/me/home/pins", query: [URLQueryItem(name: "with_values", value: "true")])
  }

  static let metricTimeout: TimeInterval = 75

  func metricValue(_ metricID: String) async throws -> JSONValue {
    var patient = AgnesAPI(origin: origin, token: token, session: session, timeout: Self.metricTimeout)
    patient.onSignal = onSignal
    return try await patient.send("GET", "/api/me/home/metrics/\(metricID.split(separator: "/").map { Self.segment(String($0)) }.joined(separator: "/"))")
  }

  func dayFeed(_ kind: DayKind, timeZone: String) async throws -> JSONValue {
    try await send("GET", "/api/me/home/day/\(kind.rawValue)", query: [URLQueryItem(name: "tz", value: timeZone)])
  }

  func dayBrief(_ kind: DayKind, id: String, timeZone: String) async throws -> JSONValue {
    try await send(
      "POST", "/api/me/home/day/brief",
      body: .object([
        "kind": .string(kind.briefKind), "id": .string(id), "tz": .string(timeZone), "numbers": .array([]),
      ]))
  }
}

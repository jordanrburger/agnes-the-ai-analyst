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

  static func decode(_ value: JSONValue) -> HistoryPage {
    let messages = (value["messages"]?.arrayValue ?? []).enumerated().map { index, message in
      ChatHistoryMessage(
        id: message["id"]?.stringValue ?? "history-\(index)",
        role: message["role"]?.stringValue ?? "",
        content: message["content"]?.stringValue ?? "",
        toolCalls: message["tool_calls"].flatMap { $0.isNull ? nil : $0 },
        createdAt: message["created_at"]?.stringValue,
        contentTruncated: message["content_truncated"]?.boolValue ?? false)
    }
    return HistoryPage(
      messages: messages,
      nextCursor: value["next_cursor"]?.stringValue,
      agentPostSeq: value["agent_post_seq"]?.intValue)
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

protocol ConversationBackend: Sendable {
  func history(sessionID: String, cursor: String?, limit: Int) async throws -> HistoryPage
  func ticket(sessionID: String) async throws -> ChatTicket
  func markRead(_ target: AgentThreadTarget, seq: Int) async throws
}

struct AgnesAPI: ConversationBackend {
  let origin: URL
  let token: String?
  let session: URLSession

  init(origin: URL, token: String?, session: URLSession = .shared) {
    self.origin = origin
    self.token = token
    self.session = session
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
    let value = try await send("GET", "/api/v1/sessions/\(Self.segment(sessionID))", query: query)
    return HistoryPage.decode(value)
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

  func revokeToken(id: String) async throws {
    _ = try await send("DELETE", "/auth/tokens/\(Self.segment(id))")
  }

  static func socketURL(_ raw: String, origin: URL) -> URL? {
    guard let resolved = URL(string: raw, relativeTo: origin)?.absoluteURL,
      var components = URLComponents(url: resolved, resolvingAgainstBaseURL: false),
      components.host?.lowercased() == origin.host?.lowercased(),
      components.port == origin.port
    else { return nil }
    switch components.scheme?.lowercased() {
    case "https", "wss": components.scheme = "wss"
    default: return nil
    }
    var items = (components.queryItems ?? []).filter { $0.name != "last_seq" }
    items.append(URLQueryItem(name: "last_seq", value: "0"))
    components.queryItems = items
    return components.url
  }

  static func segment(_ value: String) -> String {
    var allowed = CharacterSet.urlPathAllowed
    allowed.remove(charactersIn: "/")
    return value.addingPercentEncoding(withAllowedCharacters: allowed) ?? value
  }

  private func send(
    _ method: String, _ path: String, query: [URLQueryItem] = [], body: JSONValue? = nil
  ) async throws -> JSONValue {
    guard var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else {
      throw APIError.invalidResponse
    }
    components.percentEncodedPath = path
    components.queryItems = query.isEmpty ? nil : query
    guard let url = components.url else { throw APIError.invalidResponse }
    var request = URLRequest(url: url)
    request.httpMethod = method
    request.timeoutInterval = 30
    request.setValue("application/json", forHTTPHeaderField: "Accept")
    if let token { request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization") }
    if let body {
      request.setValue("application/json", forHTTPHeaderField: "Content-Type")
      request.httpBody = try JSONEncoder().encode(body)
    }
    let data: Data
    let response: URLResponse
    do {
      (data, response) = try await session.data(for: request)
    } catch {
      throw APIError.transport(error.localizedDescription)
    }
    guard let http = response as? HTTPURLResponse else { throw APIError.invalidResponse }
    guard (200..<300).contains(http.statusCode) else {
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

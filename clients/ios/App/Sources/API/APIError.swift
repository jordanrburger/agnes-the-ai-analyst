import AgnesCore
import Foundation

enum APIError: Error, Equatable {
  case unauthorized
  case agentsDisabled
  case conversationsDisabled
  case topicsDisabled
  case requiresPostgres
  case chatAccessDenied
  case chatDisabled
  case pushNotEnabled
  case rateLimited(retryAfterSeconds: Int?)
  case topicLimitReached(limit: Int?)
  case server(status: Int, code: String?, message: String?)
  case transport(String)
  case invalidResponse

  static func normalize(status: Int, body: Data, retryAfter: String?) -> APIError {
    let json = try? JSONDecoder().decode(JSONValue.self, from: body)
    switch ServerSignal.of(status: status, body: body, maintenance: nil, retryAfter: nil) {
    case .answered: break
    case .updating: return .server(status: status, code: ServerSignal.code, message: nil)
    case .maybe: return .server(status: status, code: ServerSignal.gatewayCode, message: nil)
    }
    let detail = json?["detail"]
    let code =
      detail?["code"]?.stringValue
      ?? detail?["kind"]?.stringValue
      ?? detail?["error"]?.stringValue
      ?? json?["error"]?.stringValue
      ?? detail?.stringValue
    let message = detail?["message"]?.stringValue ?? json?["message"]?.stringValue ?? detail?.stringValue
    switch (status, code) {
    case (401, _): return .unauthorized
    case (403, "agent_profiles_disabled"): return .agentsDisabled
    case (403, "chat_access_denied"): return .chatAccessDenied
    case (409, "agent_conversations_disabled"): return .conversationsDisabled
    case (409, "agent_topics_disabled"): return .topicsDisabled
    case (409, "topic_limit_reached"): return .topicLimitReached(limit: detail?["limit"]?.intValue)
    case (501, "requires_postgres_backend"): return .requiresPostgres
    case (503, "chat_disabled"): return .chatDisabled
    case (503, "push_not_enabled"): return .pushNotEnabled
    case (429, _):
      let seconds =
        retryAfter.flatMap { Int($0.trimmingCharacters(in: .whitespaces)) }
        ?? detail?["retry_after_seconds"]?.intValue
      return .rateLimited(retryAfterSeconds: seconds.flatMap { $0 > 0 ? $0 : nil })
    default:
      return .server(status: status, code: code, message: message)
    }
  }

  var isTransport: Bool {
    if case .transport = self { return true }
    return false
  }

  var isServerUpdating: Bool {
    guard case .server(let status, ServerSignal.code, _) = self else { return false }
    return ServerSignal.statuses.contains(status)
  }

  var isServerAway: Bool { awayText != nil }

  private var awayText: String? {
    guard case .server(let status, let code, _) = self, ServerSignal.statuses.contains(status) else { return nil }
    switch code {
    case ServerSignal.code: return ServerText.updating
    case ServerSignal.gatewayCode: return ServerText.maybe
    default: return nil
    }
  }

  var isFeatureOff: Bool {
    guard case .server(let status, let code, _) = self else { return false }
    if status == 404 { return true }
    return status == 403 && (code?.contains("disabled") ?? false)
  }

  var userMessage: String {
    switch self {
    case .unauthorized: PhoneText.sessionExpired
    case .agentsDisabled: "Agents are off on this instance."
    case .conversationsDisabled: "Agent conversations are off on this instance."
    case .topicsDisabled: "Topics are off on this instance."
    case .requiresPostgres: "This instance does not support agent conversations yet."
    case .chatAccessDenied: "You do not have access to chat on this instance. Ask an admin."
    case .chatDisabled: "Chat is unavailable on this instance right now."
    case .pushNotEnabled: PhoneText.pushUnavailable
    case .rateLimited(let seconds):
      seconds.map { "Too many requests. Try again in \($0) seconds." }
        ?? "Too many requests. Try again in a moment."
    case .topicLimitReached(let limit):
      limit.map { "You already have \($0) open topics with this agent. Close one on the web first." }
        ?? "You already have the most open topics allowed with this agent."
    case .server(let status, _, let message):
      awayText ?? message.map { "\($0) (\(status))" } ?? "The server answered \(status)."
    case .transport: "Could not reach the instance."
    case .invalidResponse: "The server sent an answer this app does not understand."
    }
  }
}

import AgnesCore
import Foundation

enum PushAuthorization: Equatable, Sendable {
  case notDetermined
  case denied
  case authorized
}

struct PushBinding: Codable, Equatable, Sendable {
  let id: String
  let generation: Int
  let origin: String
  let tokenID: String
  let environment: String

  func belongs(to session: AuthSession) -> Bool {
    origin == session.origin && tokenID == session.tokenID
  }

  var badgeKey: BadgeKey { BadgeKey(registrationID: id, generation: generation) }
}

struct PushPayload: Equatable, Sendable {
  let sessionID: String
  let registrationID: String
  let generation: Int

  init?(userInfo: [AnyHashable: Any]) {
    guard let sessionID = userInfo["session_id"] as? String, !sessionID.isEmpty,
      let registrationID = userInfo["registration_id"] as? String, !registrationID.isEmpty,
      let generation = (userInfo["registration_generation"] as? NSNumber)?.intValue
    else { return nil }
    self.sessionID = sessionID
    self.registrationID = registrationID
    self.generation = generation
  }

  init(sessionID: String, registrationID: String, generation: Int) {
    self.sessionID = sessionID
    self.registrationID = registrationID
    self.generation = generation
  }
}

enum PushEnvironment {
  static let infoKey = "AgnesAPNSEnvironment"

  static func value(from info: [String: Any]?) -> String? {
    guard let raw = info?[infoKey] as? String else { return nil }
    return ["sandbox", "production"].contains(raw) ? raw : nil
  }

  static var current: String? { value(from: Bundle.main.infoDictionary) }
}

enum PushRouting {
  static func webChatURL(sessionID: String, origin: URL) -> URL? {
    guard !sessionID.isEmpty, var components = URLComponents(url: origin, resolvingAgainstBaseURL: false) else {
      return nil
    }
    var allowed = CharacterSet.urlQueryAllowed
    allowed.remove(charactersIn: "&=+?#/")
    guard let value = sessionID.addingPercentEncoding(withAllowedCharacters: allowed) else { return nil }
    components.percentEncodedPath = "/chat"
    components.percentEncodedQuery = "session=\(value)"
    components.fragment = nil
    return components.url
  }

  static func lookupUnavailable(_ error: APIError) -> Bool {
    switch error {
    case .agentsDisabled, .conversationsDisabled, .requiresPostgres: true
    case .server(let status, _, _): status == 403 || status == 404
    default: false
    }
  }

  static func route(for sessionID: String, in rows: [AgentConversationRow], nonce: Int) -> AgentRoute? {
    for row in rows {
      let name = row.displayName
      if row.sessionID == sessionID {
        return AgentRoute(slug: row.agentSlug, name: name, threadID: nil, nonce: nonce)
      }
      if row.topics.contains(where: { $0.sessionID == sessionID }) {
        return AgentRoute(slug: row.agentSlug, name: name, threadID: sessionID, nonce: nonce)
      }
    }
    return nil
  }
}

struct TeardownResult: Equatable, Sendable {
  let deviceRemoved: Bool
  let revoked: Bool
  var retryAfter: TimeInterval?

  init(deviceRemoved: Bool, revoked: Bool, retryAfter: TimeInterval? = nil) {
    self.deviceRemoved = deviceRemoved
    self.revoked = revoked
    self.retryAfter = retryAfter
  }

  init(confirmed: Bool) {
    self.init(deviceRemoved: confirmed, revoked: confirmed)
  }

  var stopsPushes: Bool { deviceRemoved || revoked }
}

enum PushTeardown {
  static func run(
    deviceID: String?,
    deleteDevice: (String) async throws -> Void,
    revoke: () async throws -> Void
  ) async -> TeardownResult {
    var removed = deviceID == nil
    var retryAfter: TimeInterval?
    if let deviceID {
      do {
        try await deleteDevice(deviceID)
        removed = true
      } catch let error as APIError {
        removed = settles(error)
        retryAfter = waitHint(error)
      } catch {
        removed = false
      }
    }
    do {
      try await revoke()
      return TeardownResult(deviceRemoved: removed, revoked: true)
    } catch let error as APIError {
      let hint = [waitHint(error), retryAfter].compactMap { $0 }.max()
      return TeardownResult(deviceRemoved: removed, revoked: endsRevocation(error), retryAfter: hint)
    } catch {
      return TeardownResult(deviceRemoved: removed, revoked: false, retryAfter: retryAfter)
    }
  }

  static func waitHint(_ error: APIError) -> TimeInterval? {
    guard case .rateLimited(let seconds) = error else { return nil }
    return seconds.map(TimeInterval.init) ?? 60
  }

  static func endsRevocation(_ error: APIError) -> Bool {
    switch error {
    case .unauthorized: true
    case .server(404, let code, _): code == "Token not found"
    default: false
    }
  }

  static func settles(_ error: APIError) -> Bool {
    switch error {
    case .unauthorized: true
    case .server(let status, _, _): status == 404
    default: false
    }
  }
}

struct DeliveredCard: Equatable, Sendable {
  let identifier: String
  let sessionID: String?
  let requestID: String?
  let kind: String?
  var registrationID: String? = nil
  var generation: Int? = nil

  init(identifier: String, userInfo: [AnyHashable: Any]) {
    self.identifier = identifier
    sessionID = userInfo["session_id"] as? String
    requestID = userInfo["request_id"] as? String
    kind = userInfo["kind"] as? String
    registrationID = userInfo["registration_id"] as? String
    generation = (userInfo["registration_generation"] as? NSNumber)?.intValue
  }

  init(
    identifier: String, sessionID: String?, requestID: String?, kind: String?, registrationID: String? = nil,
    generation: Int? = nil
  ) {
    self.identifier = identifier
    self.sessionID = sessionID
    self.requestID = requestID
    self.kind = kind
    self.registrationID = registrationID
    self.generation = generation
  }

  func belongs(to binding: PushBinding) -> Bool {
    registrationID == binding.id && generation == binding.generation
  }

  func predates(_ binding: PushBinding) -> Bool {
    registrationID == binding.id && (generation ?? 0) < binding.generation
  }

  func issued(under binding: PushBinding) -> Bool {
    registrationID == binding.id && (generation ?? 0) <= binding.generation
  }
}

struct RetractPayload: Equatable, Sendable {
  let requestID: String
  let chatID: String
  let registrationID: String
  let generation: Int

  init?(userInfo: [AnyHashable: Any]) {
    guard userInfo["agnes_kind"] as? String == "retract",
      let requestID = userInfo["request_id"] as? String, !requestID.isEmpty,
      let chatID = userInfo["chat_id"] as? String, !chatID.isEmpty,
      let registrationID = userInfo["registration_id"] as? String, !registrationID.isEmpty,
      let generation = (userInfo["registration_generation"] as? NSNumber)?.intValue
    else { return nil }
    self.requestID = requestID
    self.chatID = chatID
    self.registrationID = registrationID
    self.generation = generation
  }

  init(requestID: String, chatID: String, registrationID: String, generation: Int) {
    self.requestID = requestID
    self.chatID = chatID
    self.registrationID = registrationID
    self.generation = generation
  }
}

enum BadgeTotal {
  static func sum(_ counts: [String: Int], accounts: [String]) -> Int {
    accounts.reduce(0) { total, origin in total + max(0, counts[origin] ?? 0) }
  }

  static func icon(
    stored: [BadgeRow]?, keys: [String: BadgeKey], counts: [String: Int], accounts: [String]
  ) -> Int {
    guard let stored else { return sum(counts, accounts: accounts) }
    let active = Dictionary(stored.map { ($0.key, $0.count) }, uniquingKeysWith: { first, _ in first })
    return accounts.reduce(0) { total, origin in
      for key in [keys[origin], BadgeKey.account(origin)].compactMap({ $0 }) {
        if let stored = active[key], let count = stored { return total + max(0, count) }
      }
      return total + max(0, counts[origin] ?? 0)
    }
  }
}

enum Retraction {
  static let cardKinds: Set<String> = ["approval", "question"]
  static let maxSessionChecks = 10

  static func matching(_ retract: RetractPayload, in delivered: [DeliveredCard]) -> [String] {
    delivered.filter { card in
      card.registrationID == retract.registrationID && card.requestID == retract.requestID
        && (card.sessionID == nil || card.sessionID == retract.chatID)
    }
    .map(\.identifier)
  }

  static func matchingExactly(_ retract: RetractPayload, in delivered: [DeliveredCard]) -> [String] {
    delivered.filter { card in
      card.registrationID == retract.registrationID && card.generation == retract.generation
        && card.requestID == retract.requestID && card.sessionID == retract.chatID
    }
    .map(\.identifier)
  }

  static func cardSessions(in delivered: [DeliveredCard]) -> [String] {
    var seen: Set<String> = []
    var ordered: [String] = []
    for card in delivered where isCard(card) {
      guard let session = card.sessionID, seen.insert(session).inserted else { continue }
      ordered.append(session)
    }
    return ordered
  }

  static func nextBatch(_ sessions: [String], checkedAt: [String: Int]) -> [String] {
    let ranked = sessions.enumerated().sorted { left, right in
      let leftStamp = checkedAt[left.element] ?? -1
      let rightStamp = checkedAt[right.element] ?? -1
      return leftStamp != rightStamp ? leftStamp < rightStamp : left.offset < right.offset
    }
    return ranked.prefix(maxSessionChecks).map(\.element)
  }

  static func settled(sessions: Set<String>, in delivered: [DeliveredCard]) -> [String] {
    delivered.filter { card in
      isCard(card) && card.sessionID.map(sessions.contains) == true
    }
    .map(\.identifier)
  }

  private static func isCard(_ card: DeliveredCard) -> Bool {
    card.kind.map(cardKinds.contains) == true
  }
}

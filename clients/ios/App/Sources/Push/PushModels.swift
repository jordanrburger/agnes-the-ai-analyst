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

enum PushField {
  static func text(_ value: Any?) -> String? {
    (value as? String).flatMap { $0.isEmpty ? nil : $0 }
  }

  static func integer(_ value: Any?) -> Int? {
    guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return nil }
    return number.intValue
  }

  static func date(_ value: Any?) -> Date? {
    let seconds: Double?
    switch value {
    case let number as NSNumber where CFGetTypeID(number) != CFBooleanGetTypeID(): seconds = number.doubleValue
    case let string as String: seconds = Double(string)
    default: seconds = nil
    }
    guard let seconds, seconds.isFinite, seconds > 0 else { return nil }
    return Date(timeIntervalSince1970: seconds > 100_000_000_000 ? seconds / 1000 : seconds)
  }
}

struct PushPayload: Equatable, Sendable {
  let sessionID: String?
  let registrationID: String
  let generation: Int
  var requestID: String?
  var notificationID: String?
  var deliveryID: String?
  var kind: String?
  var category: String?
  var deadline: Date?
  var notificationGeneration: Int?
  var decidable = false

  static let summaryKind = "inbox_summary"
  static let decideActions = "decide"

  init?(userInfo: [AnyHashable: Any]) {
    guard let registrationID = PushField.text(userInfo["registration_id"]),
      let generation = (userInfo["registration_generation"] as? NSNumber)?.intValue
    else { return nil }
    let sessionID = PushField.text(userInfo["session_id"])
    let notificationID = PushField.text(userInfo["notification_id"])
    let kind = PushField.text(userInfo["kind"])
    guard sessionID != nil || notificationID != nil || kind == Self.summaryKind else { return nil }
    self.kind = kind
    notificationGeneration = PushField.integer(userInfo["notification_generation"])
    self.sessionID = sessionID
    self.registrationID = registrationID
    self.generation = generation
    self.notificationID = notificationID
    requestID = PushField.text(userInfo["request_id"])
    deliveryID = PushField.text(userInfo["delivery_id"])
    category = PushField.text((userInfo["aps"] as? [AnyHashable: Any])?["category"])
    deadline = PushField.date(userInfo["deadline"])
    decidable = PushField.text(userInfo["actions"]) == Self.decideActions && sessionID != nil && requestID != nil
  }

  init(
    sessionID: String?, registrationID: String, generation: Int, requestID: String? = nil,
    notificationID: String? = nil, deliveryID: String? = nil, kind: String? = nil, category: String? = nil,
    deadline: Date? = nil, notificationGeneration: Int? = nil, decidable: Bool = false
  ) {
    self.decidable = decidable
    self.notificationGeneration = notificationGeneration
    self.sessionID = sessionID
    self.registrationID = registrationID
    self.generation = generation
    self.requestID = requestID
    self.notificationID = notificationID
    self.deliveryID = deliveryID
    self.kind = kind
    self.category = category
    self.deadline = deadline
  }

  var isSummary: Bool { sessionID == nil && notificationID == nil }

  var needsYou: Bool {
    guard !isSummary else { return false }
    return category == PushCategory.needsYou || category == PushCategory.approval
      || kind.map(Retraction.cardKinds.contains) == true
  }

  var cardKey: String {
    CardKey.of(sessionID: sessionID, requestID: requestID, notificationID: notificationID)
  }
}

enum CardKey {
  static func of(sessionID: String?, requestID: String?, notificationID: String?) -> String {
    if let requestID { return "card:\(sessionID ?? ""):\(requestID)" }
    if let notificationID { return "note:\(notificationID)" }
    return "chat:\(sessionID ?? "")"
  }
}

enum AlertLevel: String, CaseIterable, Sendable {
  case everything
  case needsYou = "needs_you"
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
  var notificationID: String? = nil
  var notificationGeneration: Int? = nil
  var deadline: Date? = nil

  init(identifier: String, userInfo: [AnyHashable: Any]) {
    self.identifier = identifier
    sessionID = userInfo["session_id"] as? String
    requestID = userInfo["request_id"] as? String
    kind = userInfo["kind"] as? String
    notificationID = PushField.text(userInfo["notification_id"])
    notificationGeneration = PushField.integer(userInfo["notification_generation"])
    deadline = PushField.date(userInfo["deadline"])
    registrationID = userInfo["registration_id"] as? String
    generation = (userInfo["registration_generation"] as? NSNumber)?.intValue
  }

  init(
    identifier: String, sessionID: String?, requestID: String?, kind: String?, registrationID: String? = nil,
    generation: Int? = nil, notificationID: String? = nil,
    notificationGeneration: Int? = nil
  ) {
    self.notificationGeneration = notificationGeneration
    self.identifier = identifier
    self.notificationID = notificationID
    self.sessionID = sessionID
    self.requestID = requestID
    self.kind = kind
    self.registrationID = registrationID
    self.generation = generation
  }

  var cardKey: String {
    CardKey.of(sessionID: sessionID, requestID: requestID, notificationID: notificationID)
  }

  private func sameCard(as payload: PushPayload) -> Bool {
    registrationID == payload.registrationID && generation == payload.generation && cardKey == payload.cardKey
      && (requestID != nil || notificationID != nil)
  }

  func copies(_ payload: PushPayload) -> Bool {
    sameCard(as: payload) && (notificationGeneration ?? 0) <= (payload.notificationGeneration ?? 0)
  }

  func supersedes(_ payload: PushPayload) -> Bool {
    sameCard(as: payload) && (notificationGeneration ?? 0) > (payload.notificationGeneration ?? 0)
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
  let requestID: String?
  let chatID: String?
  let notificationID: String?
  let registrationID: String
  let generation: Int
  var notificationGeneration: Int?

  init?(userInfo: [AnyHashable: Any]) {
    guard userInfo["agnes_kind"] as? String == "retract" || userInfo["kind"] as? String == "retract",
      let registrationID = PushField.text(userInfo["registration_id"]),
      let generation = (userInfo["registration_generation"] as? NSNumber)?.intValue
    else { return nil }
    let requestID = PushField.text(userInfo["request_id"])
    let chatID = PushField.text(userInfo["chat_id"])
    let notificationID = PushField.text(userInfo["notification_id"])
    notificationGeneration = PushField.integer(userInfo["notification_generation"])
    guard (requestID != nil && chatID != nil) || notificationID != nil else { return nil }
    self.requestID = requestID
    self.chatID = chatID
    self.notificationID = notificationID
    self.registrationID = registrationID
    self.generation = generation
  }

  init(
    requestID: String? = nil, chatID: String? = nil, notificationID: String? = nil, registrationID: String,
    generation: Int, notificationGeneration: Int? = nil
  ) {
    self.notificationGeneration = notificationGeneration
    self.requestID = requestID
    self.chatID = chatID
    self.notificationID = notificationID
    self.registrationID = registrationID
    self.generation = generation
  }

  var cardKey: String {
    CardKey.of(sessionID: chatID, requestID: chatID == nil ? nil : requestID, notificationID: notificationID)
  }

  private func namesRow(_ card: DeliveredCard) -> Bool {
    guard let notificationID, card.notificationID == notificationID else { return false }
    guard let notificationGeneration, let generation = card.notificationGeneration else { return true }
    return generation <= notificationGeneration
  }

  func names(_ card: DeliveredCard) -> Bool {
    if namesRow(card) { return true }
    guard let requestID, let chatID else { return false }
    return card.requestID == requestID && (card.sessionID == nil || card.sessionID == chatID)
  }

  func namesExactly(_ card: DeliveredCard) -> Bool {
    if namesRow(card) { return true }
    guard let requestID, let chatID else { return false }
    return card.requestID == requestID && card.sessionID == chatID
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
      card.registrationID == retract.registrationID && retract.names(card)
    }
    .map(\.identifier)
  }

  static func matchingExactly(_ retract: RetractPayload, in delivered: [DeliveredCard]) -> [String] {
    delivered.filter { card in
      card.registrationID == retract.registrationID && card.generation == retract.generation
        && retract.namesExactly(card)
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

  static func notifications(in delivered: [DeliveredCard]) -> [String] {
    var seen: Set<String> = []
    return delivered.compactMap(\.notificationID).filter { seen.insert($0).inserted }
  }

  static func settled(notifications: Set<String>, in delivered: [DeliveredCard]) -> [String] {
    delivered.filter { $0.notificationID.map(notifications.contains) == true }.map(\.identifier)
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

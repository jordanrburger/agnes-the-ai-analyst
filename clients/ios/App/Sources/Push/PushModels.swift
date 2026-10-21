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

  func matches(_ binding: PushBinding, session: AuthSession) -> Bool {
    binding.belongs(to: session) && binding.id == registrationID && binding.generation == generation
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

enum PushTeardown {
  static func run(
    deviceID: String?,
    deleteDevice: (String) async throws -> Void,
    revoke: () async throws -> Void
  ) async -> Bool {
    if let deviceID { try? await deleteDevice(deviceID) }
    return (try? await revoke()) != nil
  }
}

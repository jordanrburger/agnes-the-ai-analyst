import Foundation
import Security

struct AuthSession: Codable, Equatable, Sendable {
  let origin: String
  let token: String
  let tokenID: String
  let email: String
  let expiresAt: String?

  var originURL: URL? { URL(string: origin) }

  var displayHost: String { originURL?.host ?? origin }
}

protocol SessionStoring {
  func load() -> AuthSession?
  func save(_ session: AuthSession) -> Bool
  func wipe()
}

struct KeychainSessionStore: SessionStoring {
  func load() -> AuthSession? { SessionKeychain.load() }
  func save(_ session: AuthSession) -> Bool { SessionKeychain.save(session) }
  func wipe() { SessionKeychain.wipe() }
}

enum SessionKeychain {
  private static let service = "com.keboola.agnes.ios.session"
  private static let account = "session"

  private static var baseQuery: [String: Any] {
    [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service,
      kSecAttrAccount as String: account,
    ]
  }

  static func load() -> AuthSession? {
    var query = baseQuery
    query[kSecReturnData as String] = true
    query[kSecMatchLimit as String] = kSecMatchLimitOne
    var result: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
      let data = result as? Data
    else { return nil }
    return try? JSONDecoder().decode(AuthSession.self, from: data)
  }

  @discardableResult
  static func save(_ session: AuthSession) -> Bool {
    guard let data = try? JSONEncoder().encode(session) else { return false }
    SecItemDelete(baseQuery as CFDictionary)
    var item = baseQuery
    item[kSecValueData as String] = data
    item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
    return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
  }

  static func wipe() {
    SecItemDelete(baseQuery as CFDictionary)
  }
}

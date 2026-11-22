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

struct Account: Codable, Equatable, Sendable, Identifiable {
  let session: AuthSession
  let credential: String

  var origin: String { session.origin }
  var id: String { session.origin }

  static func signedIn(_ session: AuthSession) -> Account {
    Account(session: session, credential: UUID().uuidString)
  }
}

enum AccountsLoad: Equatable, Sendable {
  case accounts([Account], selected: String?)
  case unavailable
}

protocol AccountStoring {
  func load() -> AccountsLoad
  func save(_ account: Account) -> Bool
  func remove(origin: String)
  func select(_ origin: String?)
}

enum KeychainRead: Equatable, Sendable {
  case data(Data)
  case none
  case unavailable
}

enum KeychainList: Equatable, Sendable {
  case items([String: Data])
  case unavailable
}

protocol SecureItems {
  func read(service: String, account: String) -> KeychainRead
  func readAll(service: String) -> KeychainList
  func write(service: String, account: String, data: Data) -> Bool
  func delete(service: String, account: String)
}

enum KeychainLayout {
  static let legacyService = "com.keboola.agnes.ios.session"
  static let legacySession = "session"
  static let legacyBinding = "push-binding"
  static let accountService = "com.keboola.agnes.ios.account"
  static let bindingService = "com.keboola.agnes.ios.push-binding"
}

struct KeychainItems: SecureItems {
  private func query(service: String, account: String?) -> [String: Any] {
    var query: [String: Any] = [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: service,
    ]
    if let account { query[kSecAttrAccount as String] = account }
    return query
  }

  func read(service: String, account: String) -> KeychainRead {
    var query = query(service: service, account: account)
    query[kSecReturnData as String] = true
    query[kSecMatchLimit as String] = kSecMatchLimitOne
    var result: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &result)
    return Self.outcome(status: status, data: result as? Data)
  }

  static func outcome(status: OSStatus, data: Data?) -> KeychainRead {
    if status == errSecInteractionNotAllowed { return .unavailable }
    guard status == errSecSuccess, let data else { return .none }
    return .data(data)
  }

  func readAll(service: String) -> KeychainList {
    var query = query(service: service, account: nil)
    query[kSecReturnData as String] = true
    query[kSecReturnAttributes as String] = true
    query[kSecMatchLimit as String] = kSecMatchLimitAll
    var result: CFTypeRef?
    let status = SecItemCopyMatching(query as CFDictionary, &result)
    if status == errSecInteractionNotAllowed { return .unavailable }
    guard status == errSecSuccess, let rows = result as? [[String: Any]] else { return .items([:]) }
    var items: [String: Data] = [:]
    for row in rows {
      guard let account = row[kSecAttrAccount as String] as? String, let data = row[kSecValueData as String] as? Data
      else { continue }
      items[account] = data
    }
    return .items(items)
  }

  func write(service: String, account: String, data: Data) -> Bool {
    SecItemDelete(query(service: service, account: account) as CFDictionary)
    var item = query(service: service, account: account)
    item[kSecValueData as String] = data
    item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
    return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
  }

  func delete(service: String, account: String) {
    SecItemDelete(query(service: service, account: account) as CFDictionary)
  }
}

final class AccountStore: AccountStoring {
  static let selectedKey = "selectedInstance"

  private let items: SecureItems
  private let defaults: UserDefaults

  init(items: SecureItems = KeychainItems(), defaults: UserDefaults = .standard) {
    self.items = items
    self.defaults = defaults
  }

  func load() -> AccountsLoad {
    guard case .items(let stored) = items.readAll(service: KeychainLayout.accountService) else { return .unavailable }
    var accounts = stored.compactMap { origin, data -> Account? in
      guard let account = try? JSONDecoder().decode(Account.self, from: data), account.origin == origin else {
        return nil
      }
      return account
    }
    var selected = defaults.string(forKey: Self.selectedKey)
    switch items.read(service: KeychainLayout.legacyService, account: KeychainLayout.legacySession) {
    case .unavailable:
      return .unavailable
    case .none:
      break
    case .data(let data):
      guard let session = try? JSONDecoder().decode(AuthSession.self, from: data) else {
        items.delete(service: KeychainLayout.legacyService, account: KeychainLayout.legacySession)
        items.delete(service: KeychainLayout.legacyService, account: KeychainLayout.legacyBinding)
        break
      }
      if selected == nil || !accounts.contains(where: { $0.origin == selected }) {
        selected = session.origin
        select(session.origin)
      }
      if !accounts.contains(where: { $0.origin == session.origin }) {
        let migrated = Account.signedIn(session)
        guard save(migrated) else { return .accounts(Self.ordered(accounts + [migrated]), selected: selected) }
        accounts.append(migrated)
      }
      guard migrateBinding(of: session.origin) else { return .accounts(Self.ordered(accounts), selected: selected) }
      items.delete(service: KeychainLayout.legacyService, account: KeychainLayout.legacySession)
    }
    return .accounts(Self.ordered(accounts), selected: selected)
  }

  private func migrateBinding(of origin: String) -> Bool {
    switch items.read(service: KeychainLayout.legacyService, account: KeychainLayout.legacyBinding) {
    case .unavailable:
      return false
    case .none:
      return true
    case .data(let data):
      if let binding = try? JSONDecoder().decode(PushBinding.self, from: data), binding.origin == origin,
        items.read(service: KeychainLayout.bindingService, account: origin) == .none
      {
        guard items.write(service: KeychainLayout.bindingService, account: origin, data: data) else { return false }
      }
      items.delete(service: KeychainLayout.legacyService, account: KeychainLayout.legacyBinding)
      return true
    }
  }

  static func ordered(_ accounts: [Account]) -> [Account] {
    accounts.sorted { $0.session.displayHost == $1.session.displayHost ? $0.origin < $1.origin : $0.session.displayHost < $1.session.displayHost }
  }

  func save(_ account: Account) -> Bool {
    guard let data = try? JSONEncoder().encode(account) else { return false }
    return items.write(service: KeychainLayout.accountService, account: account.origin, data: data)
  }

  func remove(origin: String) {
    items.delete(service: KeychainLayout.accountService, account: origin)
    if defaults.string(forKey: Self.selectedKey) == origin { defaults.removeObject(forKey: Self.selectedKey) }
  }

  func select(_ origin: String?) {
    if let origin {
      defaults.set(origin, forKey: Self.selectedKey)
    } else {
      defaults.removeObject(forKey: Self.selectedKey)
    }
  }
}

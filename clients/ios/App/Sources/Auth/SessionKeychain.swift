import Foundation
import Security

struct AuthSession: Codable, Equatable, Sendable {
  let origin: String
  let token: String
  let tokenID: String
  let email: String
  let expiresAt: String?

  var originURL: URL? { URL(string: origin) }

  var displayHost: String {
    guard let url = originURL, let host = url.host else { return origin }
    return url.port.map { "\(host):\($0)" } ?? host
  }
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
  func markSignedOut(_ account: Account)
  func signedOut() -> [Account]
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
  static let retireService = "com.keboola.agnes.ios.push-retire"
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
    Self.store(
      data, query: query(service: service, account: account),
      update: { SecItemUpdate($0, $1) }, add: { SecItemAdd($0, nil) })
  }

  static func store(
    _ data: Data, query: [String: Any], update: (CFDictionary, CFDictionary) -> OSStatus,
    add: (CFDictionary) -> OSStatus
  ) -> Bool {
    let changes: [String: Any] = [kSecValueData as String: data]
    switch update(query as CFDictionary, changes as CFDictionary) {
    case errSecSuccess:
      return true
    case errSecItemNotFound:
      var item = query
      item[kSecValueData as String] = data
      item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
      return add(item as CFDictionary) == errSecSuccess
    default:
      return false
    }
  }

  func delete(service: String, account: String) {
    SecItemDelete(query(service: service, account: account) as CFDictionary)
  }
}

final class AccountStore: AccountStoring {
  static let selectedKey = "selectedInstance"
  static let retiredLegacyKey = "retiredLegacyInstance"
  static let signedOutKey = "signedOutInstances"

  private let items: SecureItems
  private let defaults: UserDefaults
  private var legacyOrigin: String?
  private var signedOutCache: [Account] = []

  private var signedOutMarks: [String: String] {
    defaults.dictionary(forKey: Self.signedOutKey) as? [String: String] ?? [:]
  }

  func markSignedOut(_ account: Account) {
    var marks = signedOutMarks
    marks[account.origin] = account.session.tokenID
    defaults.set(marks, forKey: Self.signedOutKey)
    signedOutCache.removeAll { $0.origin == account.origin }
    signedOutCache.append(account)
    if defaults.string(forKey: Self.selectedKey) == account.origin { defaults.removeObject(forKey: Self.selectedKey) }
  }

  func signedOut() -> [Account] {
    let marks = signedOutMarks
    return signedOutCache.filter { marks[$0.origin] == $0.session.tokenID }
  }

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
    let legacy = LegacyItems(items: items)
    legacyOrigin = nil
    switch legacy.session() {
    case .unavailable:
      return .unavailable
    case .none:
      defaults.removeObject(forKey: Self.retiredLegacyKey)
    case .data(let data):
      guard let session = try? JSONDecoder().decode(AuthSession.self, from: data) else {
        legacy.removeAll()
        break
      }
      if defaults.string(forKey: Self.retiredLegacyKey) == session.origin {
        legacy.removeAll()
        break
      }
      legacyOrigin = session.origin
      guard let read = legacy.binding() else { return .unavailable }
      let legacyBinding = read.value
      if selected == nil || !accounts.contains(where: { $0.origin == selected }) {
        selected = session.origin
        select(session.origin)
      }
      if accounts.contains(where: { $0.origin == session.origin }) {
        if copyBinding(legacyBinding, origin: session.origin) { legacy.removeAll() }
      } else {
        let migrated = Account.signedIn(session)
        if save(migrated) {
          if copyBinding(legacyBinding, origin: session.origin) {
            legacy.removeAll()
            accounts.append(migrated)
          } else {
            items.delete(service: KeychainLayout.accountService, account: migrated.origin)
            accounts.append(Self.legacyAccount(session))
          }
        } else {
          accounts.append(Self.legacyAccount(session))
        }
      }
    }
    let marks = signedOutMarks
    let live = accounts.filter { marks[$0.origin] != $0.session.tokenID }
    if let current = selected, !live.contains(where: { $0.origin == current }), marks[current] != nil {
      selected = nil
    }
    signedOutCache = accounts.filter { marks[$0.origin] == $0.session.tokenID }
    return .accounts(Self.ordered(live), selected: selected)
  }

  static func legacyAccount(_ session: AuthSession) -> Account {
    Account(session: session, credential: "legacy-\(session.tokenID)")
  }

  private func copyBinding(_ data: Data?, origin: String) -> Bool {
    guard let data, let binding = try? JSONDecoder().decode(PushBinding.self, from: data), binding.origin == origin,
      items.read(service: KeychainLayout.bindingService, account: origin) == .none
    else { return true }
    return items.write(service: KeychainLayout.bindingService, account: origin, data: data)
  }

  static func ordered(_ accounts: [Account]) -> [Account] {
    accounts.sorted {
      $0.session.displayHost == $1.session.displayHost
        ? $0.origin < $1.origin : $0.session.displayHost < $1.session.displayHost
    }
  }

  func save(_ account: Account) -> Bool {
    guard let data = try? JSONEncoder().encode(account) else { return false }
    return items.write(service: KeychainLayout.accountService, account: account.origin, data: data)
  }

  func remove(origin: String) {
    items.delete(service: KeychainLayout.accountService, account: origin)
    var marks = signedOutMarks
    if marks.removeValue(forKey: origin) != nil { defaults.set(marks, forKey: Self.signedOutKey) }
    signedOutCache.removeAll { $0.origin == origin }
    if legacyOrigin == origin {
      defaults.set(origin, forKey: Self.retiredLegacyKey)
      LegacyItems(items: items).removeAll()
      legacyOrigin = nil
    } else {
      LegacyItems(items: items).remove(origin: origin)
    }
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

struct LegacyItems {
  struct Read {
    let value: Data?
  }

  let items: SecureItems

  func session() -> KeychainRead {
    items.read(service: KeychainLayout.legacyService, account: KeychainLayout.legacySession)
  }

  func binding() -> Read? {
    switch items.read(service: KeychainLayout.legacyService, account: KeychainLayout.legacyBinding) {
    case .unavailable: return nil
    case .none: return Read(value: nil)
    case .data(let data): return Read(value: data)
    }
  }

  func binding(origin: String) -> PushBinding? {
    guard case .data(let data) = items.read(service: KeychainLayout.legacyService, account: KeychainLayout.legacyBinding),
      let binding = try? JSONDecoder().decode(PushBinding.self, from: data), binding.origin == origin
    else { return nil }
    return binding
  }

  func removeAll() {
    items.delete(service: KeychainLayout.legacyService, account: KeychainLayout.legacySession)
    items.delete(service: KeychainLayout.legacyService, account: KeychainLayout.legacyBinding)
  }

  func remove(origin: String) {
    if case .data(let data) = session(), let session = try? JSONDecoder().decode(AuthSession.self, from: data),
      session.origin == origin
    {
      items.delete(service: KeychainLayout.legacyService, account: KeychainLayout.legacySession)
    }
    removeBinding(origin: origin)
  }

  func removeBinding(origin: String) {
    if binding(origin: origin) != nil {
      items.delete(service: KeychainLayout.legacyService, account: KeychainLayout.legacyBinding)
    }
  }
}

struct PendingUnregister: Codable, Equatable, Sendable {
  static let baseDelay: TimeInterval = 30
  static let maxDelay: TimeInterval = 3600

  let session: AuthSession
  let binding: PushBinding
  var attempts = 0
  var nextAttempt: Date?

  var origin: String { session.origin }
  var key: String { Self.key(origin: session.origin, registrationID: binding.id, tokenID: session.tokenID) }

  static func key(origin: String, registrationID: String, tokenID: String) -> String {
    "\(origin)|\(registrationID)|\(tokenID)"
  }

  func due(at now: Date) -> Bool {
    nextAttempt.map { $0 <= now } ?? true
  }

  func retried(after result: TeardownResult, at now: Date) -> PendingUnregister {
    var next = self
    next.attempts += 1
    next.nextAttempt = now.addingTimeInterval(Self.delay(attempt: next.attempts, retryAfter: result.retryAfter))
    return next
  }

  static func delay(attempt: Int, retryAfter: TimeInterval?) -> TimeInterval {
    if let retryAfter { return min(max(retryAfter, 1), maxDelay) }
    return min(baseDelay * pow(2, Double(max(attempt, 1) - 1)), maxDelay)
  }
}

protocol PendingUnregisterStoring {
  func loadAll() -> [PendingUnregister]
  func save(_ pending: PendingUnregister) -> Bool
  func remove(_ pending: PendingUnregister)
}

struct PendingUnregisterKeychain: PendingUnregisterStoring {
  var items: SecureItems = KeychainItems()

  func loadAll() -> [PendingUnregister] {
    guard case .items(let stored) = items.readAll(service: KeychainLayout.retireService) else { return [] }
    return stored.compactMap { key, data in
      guard let pending = try? JSONDecoder().decode(PendingUnregister.self, from: data), pending.key == key
      else { return nil }
      return pending
    }
    .sorted { $0.key < $1.key }
  }

  func save(_ pending: PendingUnregister) -> Bool {
    guard let data = try? JSONEncoder().encode(pending) else { return false }
    return items.write(service: KeychainLayout.retireService, account: pending.key, data: data)
  }

  func remove(_ pending: PendingUnregister) {
    items.delete(service: KeychainLayout.retireService, account: pending.key)
  }
}

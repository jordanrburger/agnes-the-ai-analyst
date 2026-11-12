import Foundation
import Security

protocol PushBindingStoring {
  func load() -> PushBinding?
  func save(_ binding: PushBinding) -> Bool
  func wipe()
}

struct PushBindingKeychain: PushBindingStoring {
  private static let service = "com.keboola.agnes.ios.session"
  private static let account = "push-binding"

  private var baseQuery: [String: Any] {
    [
      kSecClass as String: kSecClassGenericPassword,
      kSecAttrService as String: Self.service,
      kSecAttrAccount as String: Self.account,
    ]
  }

  func load() -> PushBinding? {
    var query = baseQuery
    query[kSecReturnData as String] = true
    query[kSecMatchLimit as String] = kSecMatchLimitOne
    var result: CFTypeRef?
    guard SecItemCopyMatching(query as CFDictionary, &result) == errSecSuccess,
      let data = result as? Data
    else { return nil }
    return try? JSONDecoder().decode(PushBinding.self, from: data)
  }

  func save(_ binding: PushBinding) -> Bool {
    guard let data = try? JSONEncoder().encode(binding) else { return false }
    SecItemDelete(baseQuery as CFDictionary)
    var item = baseQuery
    item[kSecValueData as String] = data
    item[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
    return SecItemAdd(item as CFDictionary, nil) == errSecSuccess
  }

  func wipe() {
    SecItemDelete(baseQuery as CFDictionary)
  }
}

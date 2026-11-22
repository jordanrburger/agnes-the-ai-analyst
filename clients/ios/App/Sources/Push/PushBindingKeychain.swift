import Foundation

protocol PushBindingStoring {
  func load(origin: String) -> PushBinding?
  func save(_ binding: PushBinding) -> Bool
  func wipe(origin: String)
}

struct PushBindingKeychain: PushBindingStoring {
  var items: SecureItems = KeychainItems()

  func load(origin: String) -> PushBinding? {
    guard case .data(let data) = items.read(service: KeychainLayout.bindingService, account: origin),
      let binding = try? JSONDecoder().decode(PushBinding.self, from: data), binding.origin == origin
    else { return nil }
    return binding
  }

  func save(_ binding: PushBinding) -> Bool {
    guard let data = try? JSONEncoder().encode(binding) else { return false }
    return items.write(service: KeychainLayout.bindingService, account: binding.origin, data: data)
  }

  func wipe(origin: String) {
    items.delete(service: KeychainLayout.bindingService, account: origin)
  }
}

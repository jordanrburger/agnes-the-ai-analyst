import Foundation

public struct AgnesAccount: Equatable, Hashable, Sendable {
  public let profile: String
  public let origin: InstanceOrigin
  public let email: String?

  public init(profile: String, origin: InstanceOrigin, email: String?) {
    self.profile = profile
    self.origin = origin
    self.email = email
  }

  public var originURL: URL? { URL(string: origin.canonical) }

  public var host: String {
    guard let url = originURL, let host = url.host else { return origin.canonical }
    guard let port = url.port else { return host }
    return "\(host):\(port)"
  }
}

public enum AgnesProfileName {
  public static let defaultProfile = "default"
  public static let maxLength = 32
  static let fallbackStem = "server"

  public static func isValid(_ name: String) -> Bool {
    name.range(of: #"^[a-z0-9][a-z0-9-]{0,31}$"#, options: .regularExpression) != nil
  }

  public static func derive(for origin: InstanceOrigin, taken: Set<String>) -> String {
    let address = origin.canonical.components(separatedBy: "://").last ?? origin.canonical
    var stem = ""
    for character in address.lowercased() {
      if character.isASCII, character.isLetter || character.isNumber {
        stem.append(character)
      } else if !stem.isEmpty, stem.last != "-" {
        stem.append("-")
      }
    }
    stem = trimmed(String(stem.prefix(maxLength)))
    if stem.isEmpty { stem = fallbackStem }
    guard taken.contains(stem) else { return stem }
    var number = 2
    while true {
      let suffix = "-\(number)"
      let candidate = trimmed(String(stem.prefix(maxLength - suffix.count))) + suffix
      if !taken.contains(candidate) { return candidate }
      number += 1
    }
  }

  private static func trimmed(_ text: String) -> String {
    var text = text
    while text.hasSuffix("-") { text.removeLast() }
    return text
  }
}

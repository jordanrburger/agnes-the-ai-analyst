import Foundation
import Observation

enum DictationLanguage: String, CaseIterable, Identifiable, Sendable {
  case czech = "cs-CZ"
  case english = "en-US"

  var id: String { rawValue }

  var locale: Locale { Locale(identifier: rawValue) }

  static func preferred(from languages: [String]) -> DictationLanguage {
    guard let first = languages.first?.lowercased() else { return .english }
    return first == "cs" || first.hasPrefix("cs-") || first.hasPrefix("cs_") ? .czech : .english
  }
}

@MainActor
@Observable
final class DictationSettings {
  static let shared = DictationSettings()

  private static let languageKey = "dictation.language"
  private static let consentPrefix = "dictation.serverConsent."

  @ObservationIgnored private let defaults: UserDefaults
  private(set) var language: DictationLanguage
  private(set) var consents: [DictationLanguage: Bool]

  init(defaults: UserDefaults = .standard, systemLanguages: [String] = Locale.preferredLanguages) {
    self.defaults = defaults
    let stored = defaults.string(forKey: Self.languageKey).flatMap(DictationLanguage.init(rawValue:))
    language = stored ?? DictationLanguage.preferred(from: systemLanguages)
    var consents: [DictationLanguage: Bool] = [:]
    for language in DictationLanguage.allCases {
      if let value = defaults.object(forKey: Self.consentPrefix + language.rawValue) as? Bool {
        consents[language] = value
      }
    }
    self.consents = consents
  }

  func select(_ language: DictationLanguage) {
    self.language = language
    defaults.set(language.rawValue, forKey: Self.languageKey)
  }

  func serverConsent(for language: DictationLanguage) -> Bool? {
    consents[language]
  }

  func setServerConsent(_ allowed: Bool, for language: DictationLanguage) {
    consents[language] = allowed
    defaults.set(allowed, forKey: Self.consentPrefix + language.rawValue)
  }
}

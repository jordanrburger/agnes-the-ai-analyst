import Foundation

enum DictationText {
  static let dictate = "Dictate"
  static let stopDictating = "Stop dictating"
  static let sectionTitle = "Dictation"
  static let language = "Dictation language"
  static let footer =
    "Dictated text goes into the message field. Nothing is sent until you tap Send. \(PhoneText.brand) does not keep the audio."

  static func name(_ language: DictationLanguage) -> String {
    switch language {
    case .czech: "Czech"
    case .english: "English"
    }
  }

  static func downloading(_ language: DictationLanguage) -> String {
    "Downloading \(name(language)) dictation"
  }

  static func serverTitle(_ language: DictationLanguage) -> String {
    "Dictate in \(name(language)) with Apple's servers?"
  }

  static func serverMessage(_ language: DictationLanguage) -> String {
    "This iPhone cannot recognise \(name(language)) speech on the device. If you continue, your voice goes to Apple's speech recognition servers to be turned into text. \(PhoneText.brand) does not keep the audio."
  }

  static let useServer = "Use Apple's servers"
  static let keepTyping = "Keep typing"

  static func serverToggle(_ language: DictationLanguage) -> String {
    "Use Apple's servers for \(name(language))"
  }

  static let accessDenied = "Dictation needs access to the microphone and speech recognition."
  static let openSettings = "Open Settings"

  static func unsupported(_ language: DictationLanguage) -> String {
    "Dictation in \(name(language)) is not available on this iPhone. You can keep typing."
  }

  static func serverDeclined(_ language: DictationLanguage) -> String {
    "Dictation in \(name(language)) needs Apple's servers, which you turned off. You can change it in More."
  }

  static let failed = "Dictation stopped. What was recognised is in the field."
}

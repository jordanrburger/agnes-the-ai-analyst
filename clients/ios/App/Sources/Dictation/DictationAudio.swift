import AVFoundation

protocol DictationAudioSession: AnyObject {
  var category: AVAudioSession.Category { get }
  var mode: AVAudioSession.Mode { get }
  var categoryOptions: AVAudioSession.CategoryOptions { get }
  func setCategory(
    _ category: AVAudioSession.Category, mode: AVAudioSession.Mode, options: AVAudioSession.CategoryOptions
  ) throws
  func setActive(_ active: Bool, options: AVAudioSession.SetActiveOptions) throws
}

extension AVAudioSession: DictationAudioSession {}

final class DictationAudioLease {
  struct Setting: Equatable {
    let category: AVAudioSession.Category
    let mode: AVAudioSession.Mode
    let options: AVAudioSession.CategoryOptions
  }

  static let recording = Setting(category: .record, mode: .measurement, options: [])

  private let session: any DictationAudioSession
  private(set) var previous: Setting?

  init(session: any DictationAudioSession = AVAudioSession.sharedInstance()) {
    self.session = session
  }

  var isHeld: Bool { previous != nil }

  func acquire() throws {
    guard previous == nil else { return }
    let saved = Setting(category: session.category, mode: session.mode, options: session.categoryOptions)
    let recording = Self.recording
    try session.setCategory(recording.category, mode: recording.mode, options: recording.options)
    do {
      try session.setActive(true, options: [])
    } catch {
      try? session.setCategory(saved.category, mode: saved.mode, options: saved.options)
      throw error
    }
    previous = saved
  }

  func release() {
    guard let saved = previous else { return }
    previous = nil
    try? session.setActive(false, options: .notifyOthersOnDeactivation)
    try? session.setCategory(saved.category, mode: saved.mode, options: saved.options)
  }
}

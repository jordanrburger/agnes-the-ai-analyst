import Foundation
import Observation

@MainActor
@Observable
final class OfflineOpening {
  enum Phase: Equatable {
    case idle
    case waiting
    case online
    case saved(String)
    case locked(OfflineAccess)
    case closed
    case failed
  }

  static let patience: Duration = .seconds(4)

  private(set) var phase: Phase = .idle
  private(set) var attempt = 0
  private(set) var updateOffered = false

  var savedCopyID: String? {
    if case .saved(let id) = phase { return id }
    return nil
  }

  func start() -> Int {
    attempt += 1
    phase = .waiting
    updateOffered = false
    return attempt
  }

  func stop() {
    attempt += 1
    phase = .idle
    updateOffered = false
  }

  func isWaiting(_ attempt: Int) -> Bool { attempt == self.attempt && phase == .waiting }

  func loaded(_ attempt: Int) {
    guard attempt == self.attempt else { return }
    switch phase {
    case .waiting: phase = .online
    case .saved: updateOffered = true
    default: break
    }
  }

  func timedOut(_ attempt: Int, copy: OfflineCopy?) {
    guard isWaiting(attempt), let copy, copy.access == .open else { return }
    phase = .saved(copy.manifest.copyID)
  }

  func unavailable(_ attempt: Int, copy: OfflineCopy?) {
    guard isWaiting(attempt) else { return }
    guard let copy else {
      phase = .failed
      return
    }
    phase = copy.access == .open ? .saved(copy.manifest.copyID) : .locked(copy.access)
  }

  func denied(_ attempt: Int) {
    guard attempt == self.attempt else { return }
    switch phase {
    case .waiting, .saved, .locked: phase = .closed
    default: break
    }
  }

  func checked(_ attempt: Int, _ check: OfflineCheck) {
    guard attempt == self.attempt else { return }
    switch check {
    case .removed, .unauthorized, .closed:
      switch phase {
      case .waiting, .saved, .locked: phase = .closed
      default: break
      }
    case .turnedOff:
      switch phase {
      case .saved, .locked: phase = .closed
      default: break
      }
    case .suspended:
      switch phase {
      case .waiting, .saved: phase = .locked(.suspended)
      default: break
      }
    case .current, .outdated: if case .saved = phase { updateOffered = true }
    default: break
    }
  }

  func recovered(to copy: OfflineCopy?) {
    guard let copy, copy.access == .open else { return }
    switch phase {
    case .closed, .locked: phase = .saved(copy.manifest.copyID)
    default: break
    }
  }

  func copyChanged(to copy: OfflineCopy?, showing pageID: String?) {
    guard case .saved = phase else { return }
    guard let copy, copy.manifest.document(pageID: pageID) != nil else {
      phase = .closed
      return
    }
    if copy.access != .open { phase = .locked(copy.access) }
  }
}

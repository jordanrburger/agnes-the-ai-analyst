import AgnesCore
import Foundation
import LocalAuthentication
import UserNotifications

enum PushCategory {
  static let needsYou = "AGNES_NEEDS_YOU"
  static let approval = "AGNES_APPROVAL"
  static let update = "AGNES_UPDATE"
  static let review = "AGNES_REVIEW"
  static let remind = "AGNES_REMIND"
  static let approve = "AGNES_APPROVE"
  static let deny = "AGNES_DENY"

  static var all: Set<UNNotificationCategory> {
    let review = UNNotificationAction(identifier: review, title: PhoneText.pushReview, options: [.foreground])
    let remind = UNNotificationAction(identifier: remind, title: PhoneText.pushRemind, options: [])
    let approve = UNNotificationAction(
      identifier: approve, title: PhoneText.pushApprove, options: [.authenticationRequired])
    let deny = UNNotificationAction(
      identifier: deny, title: PhoneText.pushDeny, options: [.authenticationRequired, .destructive])
    return [
      UNNotificationCategory(identifier: needsYou, actions: [review, remind], intentIdentifiers: [], options: []),
      UNNotificationCategory(
        identifier: approval, actions: [approve, deny, review], intentIdentifiers: [], options: []),
      UNNotificationCategory(identifier: update, actions: [], intentIdentifiers: [], options: []),
    ]
  }
}

enum PushAction: Equatable, Sendable {
  case open
  case review
  case remind
  case approve
  case deny

  init?(identifier: String) {
    switch identifier {
    case UNNotificationDefaultActionIdentifier: self = .open
    case PushCategory.review: self = .review
    case PushCategory.remind: self = .remind
    case PushCategory.approve: self = .approve
    case PushCategory.deny: self = .deny
    default: return nil
    }
  }

  var decision: ApprovalDecision? {
    switch self {
    case .approve: .allow
    case .deny: .deny
    case .open, .review, .remind: nil
    }
  }
}

struct PendingTap: Equatable, Sendable {
  let payload: PushPayload
  let action: PushAction
  var credential: String? = nil
}

enum DeviceCheck: Equatable, Sendable {
  case allowed
  case noPasscode
  case refused
}

struct ApprovalGate {
  var check: @MainActor (String) async -> DeviceCheck
  var settled: @MainActor (String) -> Void = { _ in }

  @MainActor static let askOwner = ApprovalGate(check: { _ in
    await SystemDeviceOwnerCheck().check(reason: PhoneText.approveCheckReason)
  })
}

@MainActor
protocol DeviceOwnerChecking: AnyObject {
  func check(reason: String) async -> DeviceCheck
}

@MainActor
final class SystemDeviceOwnerCheck: DeviceOwnerChecking {
  func check(reason: String) async -> DeviceCheck {
    let context = LAContext()
    var failure: NSError?
    guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: &failure) else { return Self.outcome(failure) }
    do {
      return try await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) ? .allowed : .refused
    } catch {
      return Self.outcome(error)
    }
  }

  static func outcome(_ error: Error?) -> DeviceCheck {
    guard let error = error as NSError?, error.domain == LAError.errorDomain,
      error.code == LAError.Code.passcodeNotSet.rawValue
    else { return .refused }
    return .noPasscode
  }
}

protocol PushInboxBackend: Sendable {
  func notification(id: String) async throws -> NeedsYouItem
  func reportPushOpened(deliveryID: String) async throws
  func markNotificationRead(id: String) async throws
}

enum ReminderPlan: Equatable, Sendable {
  case later(TimeInterval)
  case keep
  case expired
}

enum Reminder {
  static let delay: TimeInterval = 300
  static let minimumRemaining: TimeInterval = 60
  static let prefix = "agnes-remind:"
  static let carried = [
    "session_id", "chat_id", "request_id", "notification_id", "kind", "registration_id", "registration_generation",
    "delivery_id", "deadline",
    "notification_generation",
  ]

  static func plan(deadline: Date?, now: Date) -> ReminderPlan {
    guard let deadline else { return .later(delay) }
    let remaining = deadline.timeIntervalSince(now)
    guard remaining > 0 else { return .expired }
    guard remaining >= minimumRemaining else { return .keep }
    return .later(remaining < 2 * delay ? remaining / 2 : delay)
  }

  static func identifier(_ payload: PushPayload) -> String {
    "\(prefix)\(payload.registrationID):\(payload.generation):\(payload.cardKey)"
      + (payload.notificationGeneration.map { ":\($0)" } ?? "")
  }

  static func content(_ original: UNNotificationContent, quiet: Bool) -> UNNotificationContent {
    let content = (original.mutableCopy() as? UNMutableNotificationContent) ?? UNMutableNotificationContent()
    var userInfo: [AnyHashable: Any] = [:]
    for key in carried {
      if let value = original.userInfo[key], value is String || value is NSNumber { userInfo[key] = value }
    }
    userInfo["aps"] = ["category": original.categoryIdentifier]
    content.userInfo = userInfo
    content.badge = nil
    content.sound = quiet ? nil : .default
    content.interruptionLevel = quiet ? .passive : .active
    return content
  }
}

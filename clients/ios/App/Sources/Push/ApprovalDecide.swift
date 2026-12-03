import AgnesCore
import Foundation
import UserNotifications

enum DecideOutcome: Equatable, Sendable {
  case sent
  case decidedHere
  case alreadyAnswered
  case noLongerWaiting
  case unconfirmed

  static func of(_ value: JSONValue) -> DecideOutcome {
    if value["delivered"]?.boolValue == true { return .sent }
    switch value["reason"]?.stringValue {
    case "already_answered": return .alreadyAnswered
    case "unknown_request": return .noLongerWaiting
    default: return .unconfirmed
    }
  }

  var notice: ApprovalNotice {
    switch self {
    case .sent: .sent
    case .decidedHere: .decidedHere
    case .alreadyAnswered: .alreadyAnswered
    case .noLongerWaiting: .noLongerWaiting
    case .unconfirmed: .openToCheck
    }
  }
}

enum ApprovalNotice: Equatable, Sendable {
  case sent
  case decidedHere
  case openToCheck
  case alreadyAnswered
  case noLongerWaiting

  func text(agent: String) -> String {
    switch self {
    case .sent: PhoneText.decideSent(agent.isEmpty ? PhoneText.brand : agent)
    case .decidedHere: PhoneText.decideDecidedHere
    case .openToCheck: PhoneText.decideOpenToCheck
    case .alreadyAnswered: PhoneText.decideAlreadyAnswered
    case .noLongerWaiting: PhoneText.decideNoLongerWaiting
    }
  }

  var quiet: Bool { self == .sent || self == .decidedHere }
}

struct ApprovalDestination: Equatable, Sendable {
  let origin: String
  let account: String
  let token: String
}

protocol ApprovalDeciding: Sendable {
  func decideApproval(sessionID: String, requestID: String, decision: ApprovalDecision) async throws -> DecideOutcome
}

struct DecideTimedOut: Error {}

@MainActor
final class ApprovalActionHandler {
  static let timeout: TimeInterval = 20
  static let budget: TimeInterval = 25
  static let noticePrefix = "agnes-decide:"

  private let resolve: @MainActor (PushPayload) -> ApprovalDestination?
  private let decider: (ApprovalDestination) -> (any ApprovalDeciding)?
  private let tray: NotificationTray
  private let sleep: @Sendable (TimeInterval) async throws -> Void
  private let budget: TimeInterval
  private let onUnauthorized: @MainActor (String, String) -> Void

  init(
    resolve: @escaping @MainActor (PushPayload) -> ApprovalDestination?,
    decider: @escaping (ApprovalDestination) -> (any ApprovalDeciding)?,
    tray: NotificationTray,
    onUnauthorized: @escaping @MainActor (String, String) -> Void,
    budget: TimeInterval = ApprovalActionHandler.budget,
    sleep: @escaping @Sendable (TimeInterval) async throws -> Void = { seconds in
      try await Task.sleep(nanoseconds: UInt64(seconds * 1_000_000_000))
    }
  ) {
    self.resolve = resolve
    self.decider = decider
    self.tray = tray
    self.onUnauthorized = onUnauthorized
    self.budget = budget
    self.sleep = sleep
  }

  static func live(model: AppModel) -> ApprovalActionHandler {
    ApprovalActionHandler(
      resolve: { [weak model] payload in model?.approvalDestination(for: payload) },
      decider: { destination in
        URL(string: destination.origin).map { AgnesAPI(origin: $0, token: destination.token, timeout: timeout) }
      },
      tray: model.reconciler.tray,
      onUnauthorized: { [weak model] origin, credential in model?.expire(origin: origin, credential: credential) })
  }

  func respond(
    _ payload: PushPayload, decision: ApprovalDecision, identifier: String, content: UNNotificationContent,
    completion: @escaping () -> Void
  ) {
    let once = Once(completion)
    let work = Task { @MainActor in
      _ = await handle(payload, decision: decision, identifier: identifier, content: content)
      once.run()
    }
    let budget = budget
    once.timer = Task { @MainActor in
      do { try await Task.sleep(nanoseconds: UInt64(budget * 1_000_000_000)) } catch { return }
      work.cancel()
      once.run()
    }
  }

  func handle(
    _ payload: PushPayload, decision: ApprovalDecision, identifier: String, content: UNNotificationContent
  ) async -> ApprovalNotice {
    let notice = await decide(payload, decision: decision)
    tray.remove([identifier])
    _ = await tray.schedule(
      Self.noticeIdentifier(payload), content: Self.noticeContent(content, notice: notice), after: nil)
    return notice
  }

  private func decide(_ payload: PushPayload, decision: ApprovalDecision) async -> ApprovalNotice {
    guard payload.decidable, let sessionID = payload.sessionID, let requestID = payload.requestID else {
      return .openToCheck
    }
    guard let target = resolve(payload), let backend = decider(target) else { return .openToCheck }
    do {
      let outcome = try await Self.bounded(Self.timeout, sleep: sleep) {
        try await backend.decideApproval(sessionID: sessionID, requestID: requestID, decision: decision)
      }
      return outcome.notice
    } catch APIError.unauthorized {
      onUnauthorized(target.origin, target.account)
      return .openToCheck
    } catch {
      return .openToCheck
    }
  }

  nonisolated static func bounded<T: Sendable>(
    _ seconds: TimeInterval, sleep: @escaping @Sendable (TimeInterval) async throws -> Void,
    _ work: @escaping @Sendable () async throws -> T
  ) async throws -> T {
    try await withThrowingTaskGroup(of: T.self) { group in
      group.addTask { try await work() }
      group.addTask {
        try await sleep(seconds)
        throw DecideTimedOut()
      }
      defer { group.cancelAll() }
      guard let first = try await group.next() else { throw DecideTimedOut() }
      return first
    }
  }

  static func noticeIdentifier(_ payload: PushPayload) -> String {
    "\(noticePrefix)\(payload.registrationID):\(payload.generation):\(payload.cardKey)"
  }

  static func noticeContent(_ original: UNNotificationContent, notice: ApprovalNotice) -> UNNotificationContent {
    let content = UNMutableNotificationContent()
    content.title = original.title
    content.subtitle = original.subtitle
    content.body = notice.text(agent: original.title)
    content.threadIdentifier = original.threadIdentifier
    content.categoryIdentifier = PushCategory.update
    content.sound = notice.quiet ? nil : .default
    content.interruptionLevel = notice.quiet ? .passive : .active
    var userInfo: [AnyHashable: Any] = [:]
    for key in Reminder.carried {
      if let value = original.userInfo[key], value is String || value is NSNumber { userInfo[key] = value }
    }
    userInfo["aps"] = ["category": PushCategory.update]
    content.userInfo = userInfo
    return content
  }
}

@MainActor
final class Once {
  private var action: (() -> Void)?
  var timer: Task<Void, Never>?

  init(_ action: @escaping () -> Void) { self.action = action }

  func run() {
    timer?.cancel()
    timer = nil
    let pending = action
    action = nil
    pending?()
  }
}

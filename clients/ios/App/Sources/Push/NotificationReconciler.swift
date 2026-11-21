import Foundation

@MainActor
protocol NotificationTray: AnyObject {
  func delivered() async -> [DeliveredCard]
  func remove(_ identifiers: [String])
  func setBadge(_ count: Int)
}

@MainActor
final class NotificationReconciler {
  typealias SettledCheck = @MainActor (String) async -> Bool

  let tray: NotificationTray
  private var checkedAt: [String: Int] = [:]
  private var serial = 0

  init(tray: NotificationTray) {
    self.tray = tray
  }

  func retract(_ payload: RetractPayload, settled: SettledCheck) async {
    let delivered = await tray.delivered()
    let direct = Retraction.matching(payload, in: delivered)
    if !direct.isEmpty { tray.remove(direct) }
    let rest = delivered.filter { !direct.contains($0.identifier) }
    guard !Retraction.settled(sessions: [payload.chatID], in: rest).isEmpty,
      await settled(payload.chatID)
    else { return }
    tray.remove(Retraction.settled(sessions: [payload.chatID], in: rest))
  }

  func reconcile(settled: SettledCheck) async {
    let delivered = await tray.delivered()
    let sessions = Retraction.cardSessions(in: delivered)
    checkedAt = checkedAt.filter { sessions.contains($0.key) }
    var done: Set<String> = []
    for session in Retraction.nextBatch(sessions, checkedAt: checkedAt) {
      serial += 1
      checkedAt[session] = serial
      if await settled(session) { done.insert(session) }
    }
    let identifiers = Retraction.settled(sessions: done, in: delivered)
    if !identifiers.isEmpty { tray.remove(identifiers) }
  }
}

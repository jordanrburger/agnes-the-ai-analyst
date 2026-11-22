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
  private var checkedAt: [String: [String: Int]] = [:]
  private var serial = 0

  init(tray: NotificationTray) {
    self.tray = tray
  }

  func retract(_ payload: RetractPayload, binding: PushBinding, settled: SettledCheck) async {
    guard payload.registrationID == binding.id, payload.generation == binding.generation else { return }
    let delivered = await tray.delivered()
    let direct = Retraction.matching(payload, in: delivered)
    if !direct.isEmpty { tray.remove(direct) }
    let rest = delivered.filter { !direct.contains($0.identifier) && $0.belongs(to: binding) }
    guard !Retraction.settled(sessions: [payload.chatID], in: rest).isEmpty,
      await settled(payload.chatID)
    else { return }
    tray.remove(Retraction.settled(sessions: [payload.chatID], in: rest))
  }

  func retractDirectly(_ payload: RetractPayload) async {
    let direct = Retraction.matchingExactly(payload, in: await tray.delivered())
    if !direct.isEmpty { tray.remove(direct) }
  }

  func reconcile(binding: PushBinding, settled: SettledCheck) async {
    let all = await tray.delivered()
    let stale = all.filter { $0.predates(binding) }.map(\.identifier)
    if !stale.isEmpty { tray.remove(stale) }
    let delivered = all.filter { $0.belongs(to: binding) }
    let sessions = Retraction.cardSessions(in: delivered)
    var stamps = (checkedAt[binding.id] ?? [:]).filter { sessions.contains($0.key) }
    var done: Set<String> = []
    for session in Retraction.nextBatch(sessions, checkedAt: stamps) {
      serial += 1
      stamps[session] = serial
      if await settled(session) { done.insert(session) }
    }
    checkedAt[binding.id] = stamps
    let identifiers = Retraction.settled(sessions: done, in: delivered)
    if !identifiers.isEmpty { tray.remove(identifiers) }
  }

  func removeAll(predating binding: PushBinding) async {
    let identifiers = await tray.delivered().filter { $0.predates(binding) }.map(\.identifier)
    if !identifiers.isEmpty { tray.remove(identifiers) }
  }

  func removeAll(issuedUnder binding: PushBinding) async {
    checkedAt[binding.id] = nil
    let identifiers = await tray.delivered().filter { $0.issued(under: binding) }.map(\.identifier)
    if !identifiers.isEmpty { tray.remove(identifiers) }
  }
}

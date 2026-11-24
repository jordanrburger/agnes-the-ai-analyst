import Foundation
import UserNotifications

@MainActor
protocol NotificationTray: AnyObject {
  func delivered() async -> [DeliveredCard]
  func remove(_ identifiers: [String])
  func scheduled() async -> [DeliveredCard]
  func schedule(_ identifier: String, content: UNNotificationContent, after delay: TimeInterval?) async
  func cancel(_ identifiers: [String])
  func setBadge(_ count: Int)
}

@MainActor
final class NotificationReconciler {
  typealias SettledCheck = @MainActor (String) async -> Bool

  let tray: NotificationTray
  private var checkedAt: [String: [String: Int]] = [:]
  private var checkedNotificationsAt: [String: [String: Int]] = [:]
  private var serial = 0
  private var retractSerial = 0
  private var retractedAt: [String: Int] = [:]

  init(tray: NotificationTray) {
    self.tray = tray
  }

  private func shown() async -> [DeliveredCard] {
    await tray.delivered() + tray.scheduled()
  }

  private func drop(_ identifiers: [String]) {
    guard !identifiers.isEmpty else { return }
    tray.cancel(identifiers)
    tray.remove(identifiers)
  }

  private func note(_ payload: RetractPayload) {
    retractSerial += 1
    if retractedAt.count >= 200 { retractedAt = [:] }
    retractedAt["\(payload.registrationID):\(payload.cardKey)"] = retractSerial
  }

  func remind(
    _ payload: PushPayload, content: UNNotificationContent, now: Date, allowed: @MainActor () -> Bool
  ) async {
    guard allowed() else { return }
    let started = retractSerial
    let identifier = Reminder.identifier(payload)
    let delay = Reminder.delay(deadline: payload.deadline, now: now)
    await tray.schedule(identifier, content: Reminder.content(content, quiet: delay == nil), after: delay)
    let retracted = retractedAt["\(payload.registrationID):\(payload.cardKey)"].map { $0 > started } ?? false
    if retracted || !allowed() { drop([identifier]) }
  }

  func dropReminders(where gone: @MainActor (DeliveredCard) -> Bool) async {
    drop(await shown().filter { $0.identifier.hasPrefix(Reminder.prefix) && gone($0) }.map(\.identifier))
  }

  func retract(_ payload: RetractPayload, binding: PushBinding, settled: SettledCheck) async {
    guard payload.registrationID == binding.id, payload.generation == binding.generation else { return }
    note(payload)
    let delivered = await shown()
    let direct = Retraction.matching(payload, in: delivered)
    drop(direct)
    guard let chatID = payload.chatID else { return }
    let rest = delivered.filter { !direct.contains($0.identifier) && $0.belongs(to: binding) }
    guard !Retraction.settled(sessions: [chatID], in: rest).isEmpty, await settled(chatID) else { return }
    drop(Retraction.settled(sessions: [chatID], in: rest))
  }

  func retractDirectly(_ payload: RetractPayload) async {
    note(payload)
    drop(Retraction.matchingExactly(payload, in: await shown()))
  }

  func reconcile(
    binding: PushBinding, settled: SettledCheck, notificationSettled: SettledCheck = { _ in false }
  ) async {
    let all = await shown()
    drop(all.filter { $0.predates(binding) }.map(\.identifier))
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
    drop(Retraction.settled(sessions: done, in: delivered))
    let notes = Retraction.notifications(in: delivered)
    var noteStamps = (checkedNotificationsAt[binding.id] ?? [:]).filter { notes.contains($0.key) }
    var doneNotes: Set<String> = []
    for note in Retraction.nextBatch(notes, checkedAt: noteStamps) {
      serial += 1
      noteStamps[note] = serial
      if await notificationSettled(note) { doneNotes.insert(note) }
    }
    checkedNotificationsAt[binding.id] = noteStamps
    drop(Retraction.settled(notifications: doneNotes, in: delivered))
  }

  func removeAll(predating binding: PushBinding) async {
    drop(await shown().filter { $0.predates(binding) }.map(\.identifier))
  }

  func removeAll(issuedUnder binding: PushBinding) async {
    checkedAt[binding.id] = nil
    checkedNotificationsAt[binding.id] = nil
    drop(await shown().filter { $0.issued(under: binding) }.map(\.identifier))
  }
}

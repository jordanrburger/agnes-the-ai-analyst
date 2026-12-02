import Foundation
import UserNotifications

@MainActor
protocol NotificationTray: AnyObject {
  func delivered() async -> [DeliveredCard]
  func remove(_ identifiers: [String])
  func scheduled() async -> [DeliveredCard]
  func schedule(_ identifier: String, content: UNNotificationContent, after delay: TimeInterval?) async -> Bool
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
  private struct Retracted {
    var at: Date
    var generation: Int?
    var anyAt: Date?
  }

  static let maxRetracted = 200
  private let now: () -> Date
  private var retracted: [String: Retracted] = [:]

  init(tray: NotificationTray, now: @escaping () -> Date = Date.init) {
    self.tray = tray
    self.now = now
  }

  private func shown() async -> [DeliveredCard] {
    await tray.delivered() + tray.scheduled()
  }

  private func unchanged(_ cards: [DeliveredCard]) async -> [DeliveredCard] {
    await shown().filter(cards.contains)
  }

  private func drop(_ identifiers: [String]) {
    guard !identifiers.isEmpty else { return }
    tray.cancel(identifiers)
    tray.remove(identifiers)
  }

  private static func key(_ registrationID: String, _ generation: Int, _ card: String) -> String {
    "\(registrationID):\(generation):\(card)"
  }

  private func note(_ payload: RetractPayload) {
    let key = Self.key(payload.registrationID, payload.generation, payload.cardKey)
    if retracted.count >= Self.maxRetracted, retracted[key] == nil,
      let oldest = retracted.min(by: { $0.value.at < $1.value.at })?.key
    {
      retracted[oldest] = nil
    }
    let time = now()
    var record = retracted[key] ?? Retracted(at: time)
    record.at = max(record.at, time)
    if let generation = payload.notificationGeneration {
      record.generation = max(record.generation ?? generation, generation)
    } else {
      record.anyAt = time
    }
    retracted[key] = record
  }

  private func wasRetracted(_ payload: PushPayload, deliveredAt: Date) -> Bool {
    let key = Self.key(payload.registrationID, payload.generation, payload.cardKey)
    guard let record = retracted[key] else { return false }
    guard let mine = payload.notificationGeneration else { return deliveredAt <= record.at }
    if let known = record.generation, mine <= known { return true }
    return record.anyAt.map { deliveredAt <= $0 } ?? false
  }

  func remind(
    _ payload: PushPayload, content: UNNotificationContent, deliveredAt: Date, allowed: @MainActor () -> Bool
  ) async {
    guard allowed(), !wasRetracted(payload, deliveredAt: deliveredAt) else { return }
    let identifier = Reminder.identifier(payload)
    let delay: TimeInterval?
    switch Reminder.plan(deadline: payload.deadline, now: now()) {
    case .later(let seconds): delay = seconds
    case .keep: delay = nil
    case .expired:
      drop(await shown().filter { $0.copies(payload) }.map(\.identifier))
      return
    }
    var kept = await tray.schedule(identifier, content: Reminder.content(content, quiet: delay == nil), after: delay)
    var waits = delay != nil
    if !kept {
      waits = false
      kept = await tray.schedule(identifier, content: Reminder.content(content, quiet: true), after: nil)
    }
    if wasRetracted(payload, deliveredAt: deliveredAt) || !allowed() {
      drop([identifier])
      return
    }
    if await shown().contains(where: { $0.supersedes(payload) }) {
      drop([identifier])
      return
    }
    guard kept else { return }
    let delivered = await tray.delivered().filter { $0.copies(payload) && (waits || $0.identifier != identifier) }
    if !delivered.isEmpty { tray.remove(delivered.map(\.identifier)) }
    let pending = await tray.scheduled().filter { $0.copies(payload) && $0.identifier != identifier }
    if !pending.isEmpty { tray.cancel(pending.map(\.identifier)) }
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
    drop(Retraction.settled(sessions: done, in: await unchanged(delivered)))
    let notes = Retraction.notifications(in: delivered)
    var noteStamps = (checkedNotificationsAt[binding.id] ?? [:]).filter { notes.contains($0.key) }
    var doneNotes: Set<String> = []
    for note in Retraction.nextBatch(notes, checkedAt: noteStamps) {
      serial += 1
      noteStamps[note] = serial
      if await notificationSettled(note) { doneNotes.insert(note) }
    }
    checkedNotificationsAt[binding.id] = noteStamps
    drop(Retraction.settled(notifications: doneNotes, in: await unchanged(delivered)))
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

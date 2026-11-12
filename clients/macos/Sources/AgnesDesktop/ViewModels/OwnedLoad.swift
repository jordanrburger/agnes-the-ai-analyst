import Foundation

@MainActor
final class OwnedLoad<Key: Equatable> {
  enum Mode {
    case ensure(maxAge: TimeInterval)
    case share
    case replace
  }

  private struct Flight {
    let key: Key
    let id: Int
    let task: Task<Void, Never>
  }

  private var flight: Flight?
  private var completed: (key: Key, at: Date)?
  private var nextID = 0
  private let clock: () -> Date

  init(clock: @escaping () -> Date = Date.init) {
    self.clock = clock
  }

  var isInFlight: Bool { flight != nil }
  var lastCompletedAt: Date? { completed?.at }

  func run(
    _ key: Key, mode: Mode,
    _ body: @escaping @MainActor (_ isCurrent: @escaping @MainActor () -> Bool) async -> Bool
  ) async {
    switch mode {
    case .ensure(let maxAge):
      if let completed, completed.key == key, clock().timeIntervalSince(completed.at) < maxAge {
        return
      }
      if let flight, flight.key == key {
        await flight.task.value
        return
      }
    case .share:
      if let flight, flight.key == key {
        await flight.task.value
        return
      }
    case .replace:
      break
    }
    flight?.task.cancel()
    nextID += 1
    let id = nextID
    let task = Task { @MainActor [weak self] in
      let succeeded = await body { [weak self] in self?.flight?.id == id }
      guard let self, self.flight?.id == id else { return }
      self.flight = nil
      if succeeded { self.completed = (key, self.clock()) }
    }
    flight = Flight(key: key, id: id, task: task)
    await task.value
  }

  func markStale() {
    completed = nil
  }

  func cancel() {
    flight?.task.cancel()
    flight = nil
    completed = nil
  }
}

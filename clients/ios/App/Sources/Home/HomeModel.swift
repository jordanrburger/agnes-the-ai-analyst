import AgnesCore
import Foundation
import Observation

protocol HomeBackend: Sendable {
  func monitoringBrief() async throws -> JSONValue
  func recordDeliveries(_ findings: [FindingLine]) async throws
  func homePins() async throws -> JSONValue
  func dayFeed(_ kind: DayKind, timeZone: String) async throws -> JSONValue
  func dayBrief(_ kind: DayKind, id: String, timeZone: String) async throws -> JSONValue
}

enum HomeLoad: Equatable, Sendable {
  case idle
  case loading
  case ready
  case hidden
  case failed(String)
}

struct HomeSection<Value: Equatable & Sendable>: Equatable, Sendable {
  var value: Value?
  var loadedAt: Date?
  var load: HomeLoad = .idle
  var fromCache = false

  var hidden: Bool { load == .hidden }
}

@MainActor
@Observable
final class HomeModel {
  nonisolated static let clientID = "iphone"

  private(set) var numbers = HomeSection<WatchedNumbers>()
  private(set) var meetings = HomeSection<DayFeed>()
  private(set) var tasks = HomeSection<DayFeed>()

  let account: Account
  @ObservationIgnored let backend: any HomeBackend
  @ObservationIgnored private let cache: HomeCache
  @ObservationIgnored private let isCurrent: @MainActor () -> Bool
  @ObservationIgnored private let onUnauthorized: @MainActor () -> Void
  @ObservationIgnored private let now: () -> Date
  @ObservationIgnored let timeZone: String
  @ObservationIgnored private var serials: [String: Int] = [:]
  @ObservationIgnored private var delivered: Set<String> = []
  @ObservationIgnored private var delivering: Set<String> = []

  init(
    account: Account, backend: any HomeBackend, cache: HomeCache, isCurrent: @escaping @MainActor () -> Bool,
    onUnauthorized: @escaping @MainActor () -> Void, now: @escaping () -> Date = Date.init,
    timeZone: String = TimeZone.current.identifier
  ) {
    self.account = account
    self.backend = backend
    self.cache = cache
    self.isCurrent = isCurrent
    self.onUnauthorized = onUnauthorized
    self.now = now
    self.timeZone = timeZone
    if let snapshot = cache.load(account) {
      numbers = HomeSection(value: snapshot.numbers, loadedAt: snapshot.numbersAt, fromCache: snapshot.numbers != nil)
      meetings = HomeSection(value: snapshot.meetings, loadedAt: snapshot.meetingsAt, fromCache: snapshot.meetings != nil)
      tasks = HomeSection(value: snapshot.tasks, loadedAt: snapshot.tasksAt, fromCache: snapshot.tasks != nil)
    }
  }

  func refresh() async {
    async let numbersDone: Void = loadNumbers()
    async let meetingsDone: Void = loadDay(.meetings)
    async let tasksDone: Void = loadDay(.tasks)
    _ = await (numbersDone, meetingsDone, tasksDone)
  }

  private func begin(_ key: String) -> Int {
    serials[key, default: 0] += 1
    return serials[key, default: 0]
  }

  private func accepts(_ key: String, _ serial: Int) -> Bool {
    serials[key] == serial && isCurrent()
  }

  private func unauthorized() {
    guard isCurrent() else { return }
    onUnauthorized()
  }

  func loadNumbers() async {
    let serial = begin("numbers")
    numbers.load = .loading
    var monitoringOff = false
    var result: WatchedNumbers
    do {
      result = WatchedNumbers.fromBrief(try await backend.monitoringBrief())
    } catch APIError.unauthorized {
      return unauthorized()
    } catch let error as APIError where error.isFeatureOff {
      monitoringOff = true
      result = WatchedNumbers(numbers: [], findings: [], origin: .monitoring)
    } catch {
      guard accepts("numbers", serial) else { return }
      numbers.load = .failed(Self.message(error))
      return
    }
    if result.numbers.isEmpty {
      do {
        let pins = WatchedNumbers.fromPins(try await backend.homePins())
        if !pins.isEmpty || monitoringOff {
          result.numbers = pins
          result.origin = .pins
        }
      } catch APIError.unauthorized {
        return unauthorized()
      } catch let error as APIError where error.isFeatureOff {
        if monitoringOff {
          guard accepts("numbers", serial) else { return }
          numbers = HomeSection(load: .hidden)
          store()
          return
        }
      } catch {
        if monitoringOff {
          guard accepts("numbers", serial) else { return }
          numbers.load = .failed(Self.message(error))
          return
        }
      }
    }
    guard accepts("numbers", serial) else { return }
    numbers = HomeSection(value: result, loadedAt: now(), load: .ready)
    store()
  }

  func loadDay(_ kind: DayKind) async {
    let key = kind.rawValue
    let serial = begin(key)
    update(kind) { $0.load = .loading }
    do {
      let feed = DayFeed.decode(try await backend.dayFeed(kind, timeZone: timeZone))
      guard accepts(key, serial) else { return }
      update(kind) { $0 = HomeSection(value: feed, loadedAt: now(), load: .ready) }
      store()
    } catch APIError.unauthorized {
      unauthorized()
    } catch let error as APIError where error.isFeatureOff {
      guard accepts(key, serial) else { return }
      update(kind) { $0 = HomeSection(load: .hidden) }
      store()
    } catch {
      guard accepts(key, serial) else { return }
      update(kind) { $0.load = .failed(Self.message(error)) }
    }
  }

  private func update(_ kind: DayKind, _ change: (inout HomeSection<DayFeed>) -> Void) {
    switch kind {
    case .meetings: change(&meetings)
    case .tasks: change(&tasks)
    }
  }

  private func store() {
    guard isCurrent() else { return }
    cache.save(
      HomeSnapshot(
        numbers: numbers.value, numbersAt: numbers.loadedAt, meetings: meetings.value, meetingsAt: meetings.loadedAt,
        tasks: tasks.value, tasksAt: tasks.loadedAt),
      for: account)
  }

  func shown(_ finding: FindingLine) async {
    let key = finding.deliveryKey
    guard isCurrent(), numbers.value?.findings.contains(finding) == true, !delivered.contains(key),
      delivering.insert(key).inserted
    else { return }
    defer { delivering.remove(key) }
    do {
      try await backend.recordDeliveries([finding])
      delivered.insert(key)
    } catch APIError.unauthorized {
      unauthorized()
    } catch {
      return
    }
  }

  static func message(_ error: Error) -> String {
    (error as? APIError ?? .transport(error.localizedDescription)).userMessage
  }
}

@MainActor
@Observable
final class DayBriefModel {
  enum Phase: Equatable {
    case loading
    case ready(DayBrief)
    case limited(Int?)
    case failed(String)
  }

  private(set) var phase: Phase = .loading
  let kind: DayKind
  let item: DayItem

  init(kind: DayKind, item: DayItem) {
    self.kind = kind
    self.item = item
  }

  func load(_ home: HomeModel, onUnauthorized: @MainActor () -> Void) async {
    phase = .loading
    do {
      let brief = DayBrief.decode(try await home.backend.dayBrief(kind, id: item.id, timeZone: home.timeZone))
      guard !Task.isCancelled else { return }
      phase = .ready(brief)
    } catch APIError.unauthorized {
      onUnauthorized()
    } catch APIError.rateLimited(let seconds) {
      guard !Task.isCancelled else { return }
      phase = .limited(seconds)
    } catch {
      guard !Task.isCancelled else { return }
      phase = .failed(HomeModel.message(error))
    }
  }
}

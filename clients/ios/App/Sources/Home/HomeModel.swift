import AgnesCore
import CoreGraphics
import Foundation
import Observation

protocol HomeBackend: Sendable {
  func monitoringBrief() async throws -> JSONValue
  func recordDeliveries(_ findings: [FindingLine]) async throws
  func homePins() async throws -> JSONValue
  func metricValue(_ metricID: String) async throws -> JSONValue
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

  var isStale: Bool {
    guard value != nil else { return false }
    if case .failed = load { return true }
    return fromCache && load != .ready
  }
}

@MainActor
@Observable
final class HomeModel {
  nonisolated static let clientID = "iphone"

  private(set) var numbers = HomeSection<WatchedNumbers>()
  private(set) var meetings = HomeSection<DayFeed>()
  private(set) var tasks = HomeSection<DayFeed>()

  let account: Account
  let revision: Int
  @ObservationIgnored let backend: any HomeBackend
  @ObservationIgnored private let cache: HomeCache
  @ObservationIgnored private let isCurrent: @MainActor () -> Bool
  @ObservationIgnored private let onUnauthorized: @MainActor () -> Void
  @ObservationIgnored private let now: () -> Date
  @ObservationIgnored let timeZone: String
  @ObservationIgnored private var serials: [String: Int] = [:]
  @ObservationIgnored private var delivered: Set<String> = []
  @ObservationIgnored private var delivering: Set<String> = []
  @ObservationIgnored private var findingFrames: [String: CGRect] = [:]
  @ObservationIgnored private var viewport: CGRect?
  @ObservationIgnored private var unobscured = false
  @ObservationIgnored private(set) var retired = false

  init(
    account: Account, backend: any HomeBackend, cache: HomeCache, isCurrent: @escaping @MainActor () -> Bool,
    onUnauthorized: @escaping @MainActor () -> Void, now: @escaping () -> Date = Date.init,
    timeZone: String = TimeZone.current.identifier, revision: Int = 0
  ) {
    self.account = account
    self.revision = revision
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
    !retired && serials[key] == serial && isCurrent()
  }

  private var live: Bool { !retired && isCurrent() }

  func retire() {
    retired = true
    findingFrames = [:]
    viewport = nil
    unobscured = false
  }

  private func unauthorized() {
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
        let listed = try await backend.homePins()
        let live = try await metricValues(listed)
        let pins = WatchedNumbers.fromPins(listed, liveValues: live)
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
    deliverVisible()
  }

  func metricValues(_ listed: JSONValue) async throws -> [String: JSONValue] {
    let wanted = WatchedNumbers.shownPins(listed).compactMap { pin -> (String, String)? in
      guard pin["kind"]?.stringValue == "metric", pin["last_value"]?.isNull ?? true,
        let id = nonEmptyText(pin["id"]), let metric = nonEmptyText(pin["query_name"])
      else { return nil }
      return (id, metric)
    }
    guard !wanted.isEmpty else { return [:] }
    let backend = backend
    return try await withThrowingTaskGroup(of: (String, JSONValue?).self) { group in
      for (id, metric) in wanted {
        group.addTask {
          do {
            return (id, try await backend.metricValue(metric))
          } catch APIError.unauthorized {
            throw APIError.unauthorized
          } catch {
            return (id, nil)
          }
        }
      }
      var values: [String: JSONValue] = [:]
      for try await (id, value) in group {
        if let value { values[id] = value }
      }
      return values
    }
  }

  func loadDay(_ kind: DayKind) async {
    let key = kind.rawValue
    let serial = begin(key)
    update(kind) { $0.load = .loading }
    do {
      let feed = DayFeed.decode(try await backend.dayFeed(kind, timeZone: timeZone))
      guard accepts(key, serial) else { return }
      if feed.state == .error {
        let message = feed.message ?? PhoneText.dayFailed(kind)
        update(kind) { section in
          if section.value?.state == .ready {
            section.load = .failed(message)
          } else {
            section = HomeSection(value: feed, loadedAt: now(), load: .ready)
          }
        }
        return
      }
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
    guard live else { return }
    cache.save(
      HomeSnapshot(
        numbers: numbers.value, numbersAt: numbers.loadedAt, meetings: meetings.value, meetingsAt: meetings.loadedAt,
        tasks: tasks.value, tasksAt: tasks.loadedAt),
      for: account)
  }

  func findingFrame(_ finding: FindingLine, _ frame: CGRect?) {
    findingFrames[finding.id] = frame
    deliverVisible()
  }

  func setViewport(_ rect: CGRect?) {
    viewport = rect
    deliverVisible()
  }

  static func onScreen(_ frame: CGRect?, in viewport: CGRect?) -> Bool {
    guard let frame, let viewport, frame.height > 0 else { return false }
    let shared = frame.intersection(viewport)
    return !shared.isNull && shared.height >= frame.height / 2
  }

  func setUnobscured(_ value: Bool) {
    unobscured = value
    deliverVisible()
  }

  @discardableResult
  func deliverVisible() -> Task<Void, Never>? {
    guard live, unobscured else { return nil }
    let due = (numbers.value?.findings ?? []).filter { finding in
      Self.onScreen(findingFrames[finding.id], in: viewport) && !delivered.contains(finding.deliveryKey)
        && !delivering.contains(finding.deliveryKey)
    }
    guard !due.isEmpty else { return nil }
    for finding in due { delivering.insert(finding.deliveryKey) }
    pendingDelivery = Task { await record(due) }
    return pendingDelivery
  }

  @ObservationIgnored private(set) var pendingDelivery: Task<Void, Never>?

  private func record(_ findings: [FindingLine]) async {
    defer { for finding in findings { delivering.remove(finding.deliveryKey) } }
    do {
      try await backend.recordDeliveries(findings)
      for finding in findings { delivered.insert(finding.deliveryKey) }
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

extension HomeModel {
  static func make(for app: AppModel, backend: (any HomeBackend)? = nil, viewport: CGRect? = nil) -> HomeModel? {
    guard let account = app.selectedAccount, let api = app.api else { return nil }
    let revision = app.loginRevision
    let model = HomeModel(
      account: account, backend: backend ?? api, cache: app.homeCache,
      isCurrent: { [weak app] in app?.loginRevision == revision && app?.selectedAccount == account },
      onUnauthorized: { [weak app] in app?.expire(rejecting: api) }, revision: revision)
    model.setViewport(viewport)
    return model
  }

  func belongs(to app: AppModel) -> Bool {
    !retired && revision == app.loginRevision && account == app.selectedAccount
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
    guard !home.retired else { return }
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

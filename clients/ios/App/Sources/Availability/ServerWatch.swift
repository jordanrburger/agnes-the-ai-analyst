import AgnesCore
import Foundation
import Observation

enum ServerSignal: Equatable, Sendable {
  case answered
  case updating(retryAfter: TimeInterval?)
  case maybe(retryAfter: TimeInterval?)

  static let statuses: Set<Int> = [502, 503, 504]
  static let code = "server_upgrading"
  static let gatewayCode = "gateway_unavailable"
  static let header = "X-Agnes-Maintenance"

  static func of(status: Int, body: Data, maintenance: String?, retryAfter: String?) -> ServerSignal {
    guard statuses.contains(status) else { return .answered }
    let json = try? JSONDecoder().decode(JSONValue.self, from: body)
    let wait = retryAfter.flatMap { TimeInterval($0.trimmingCharacters(in: .whitespaces)) }
      ?? json?["retry_after"]?.intValue.map(TimeInterval.init)
    if maintenance?.isEmpty == false || json?["error"]?.stringValue == code { return .updating(retryAfter: wait) }
    return json?.objectValue == nil ? .maybe(retryAfter: wait) : .answered
  }

  static func of(_ response: HTTPURLResponse, body: Data) -> ServerSignal {
    of(
      status: response.statusCode, body: body, maintenance: response.value(forHTTPHeaderField: header),
      retryAfter: response.value(forHTTPHeaderField: "Retry-After"))
  }

  var retryAfter: TimeInterval? {
    switch self {
    case .answered: nil
    case .updating(let wait), .maybe(let wait): wait
    }
  }
}

struct ServerBackoff: Equatable, Sendable {
  static let first: TimeInterval = 15
  static let shortest: TimeInterval = 5
  static let longest: TimeInterval = 30
  static let spread = 0.2

  private(set) var last: TimeInterval?

  mutating func next(retryAfter: TimeInterval?, jitter: Double) -> TimeInterval {
    let asked = min(Self.longest, max(Self.shortest, retryAfter ?? Self.first))
    let base = last.map { min(Self.longest, max(asked, $0 * 1.5)) } ?? asked
    last = base
    return base * (1 + Self.spread * min(1, max(0, jitter)))
  }
}

struct ServerOutage: Equatable, Sendable {
  static let patience: TimeInterval = 300

  var certain: Bool
  var waited: TimeInterval = 0

  enum Kind: Equatable, Sendable {
    case updating
    case maybe
    case slow
  }

  var slow: Bool { waited >= Self.patience }

  var kind: Kind { slow ? .slow : certain ? .updating : .maybe }
}

struct ServerPatience: Equatable, Sendable {
  private(set) var outage: ServerOutage?
  private var backoff = ServerBackoff()

  mutating func refused(_ error: APIError, jitter: Double = Double.random(in: 0...1)) -> TimeInterval? {
    guard error.isServerAway || (outage != nil && error.isTransport) else { return nil }
    let certain = outage?.certain == true || error.isServerUpdating
    outage = ServerOutage(certain: certain, waited: outage?.waited ?? 0)
    return backoff.next(retryAfter: nil, jitter: jitter)
  }

  mutating func waited(_ seconds: TimeInterval) { outage?.waited += seconds }

  mutating func answered() { self = ServerPatience() }
}

@MainActor
@Observable
final class ServerWatch {
  typealias Instant = ContinuousClock.Instant

  private(set) var outages: [String: ServerOutage] = [:]
  private(set) var returns: [String: Int] = [:]
  private(set) var checking: Set<String> = []
  var active = false {
    didSet { if active != oldValue { activeChanged() } }
  }

  @ObservationIgnored private var probes: [String: (id: UUID, task: Task<Void, Never>)] = [:]
  @ObservationIgnored private var seen: [String: Instant] = [:]
  @ObservationIgnored private var returned: [String: Instant] = [:]
  @ObservationIgnored private var retryAfter: [String: TimeInterval] = [:]
  @ObservationIgnored private let probe: @Sendable (String) async -> ServerSignal?
  @ObservationIgnored private let sleep: @Sendable (TimeInterval) async throws -> Void
  @ObservationIgnored private let jitter: () -> Double
  @ObservationIgnored private let clock: @MainActor () -> Instant

  init(
    probe: (@Sendable (String) async -> ServerSignal?)? = nil,
    sleep: @escaping @Sendable (TimeInterval) async throws -> Void = { try await Task.sleep(for: .seconds($0)) },
    jitter: @escaping () -> Double = { Double.random(in: 0...1) }, clock: @escaping @MainActor () -> Instant = { .now }
  ) {
    self.clock = clock
    self.probe = probe ?? Self.ask
    self.sleep = sleep
    self.jitter = jitter
  }

  func outage(_ origin: String?) -> ServerOutage? { origin.flatMap { outages[$0] } }

  func isAway(_ origin: String?) -> Bool { outage(origin) != nil }

  func returns(_ origin: String) -> Int { returns[origin, default: 0] }

  func heard(_ signal: ServerSignal, origin: String, started: Instant, now: Instant? = nil) {
    let now = now ?? clock()
    if signal == .answered {
      if outages[origin] != nil, let seen = seen[origin], started > seen { recover(origin, now: now) }
      return
    }
    if let returned = returned[origin], started <= returned { return }
    note(signal, origin: origin, now: now)
    if probes[origin] == nil { start(origin, immediately: false) }
  }

  func tryAgain(_ origin: String) {
    guard outages[origin] != nil, !checking.contains(origin) else { return }
    start(origin, immediately: true)
  }

  func end(_ origin: String) {
    stop(origin)
    outages[origin] = nil
    seen[origin] = nil
    returned[origin] = nil
    retryAfter[origin] = nil
  }

  private func note(_ signal: ServerSignal, origin: String, now: Instant) {
    var certain = outages[origin]?.certain ?? false
    if case .updating = signal { certain = true }
    outages[origin] = ServerOutage(certain: certain, waited: outages[origin]?.waited ?? 0)
    seen[origin] = now
    retryAfter[origin] = signal.retryAfter
  }

  private func recover(_ origin: String, now: Instant) {
    stop(origin)
    outages[origin] = nil
    seen[origin] = nil
    retryAfter[origin] = nil
    returned[origin] = now
    returns[origin, default: 0] += 1
  }

  private func stop(_ origin: String) {
    probes.removeValue(forKey: origin)?.task.cancel()
    checking.remove(origin)
  }

  private func activeChanged() {
    for origin in outages.keys.sorted() {
      if active { start(origin, immediately: true) } else { stop(origin) }
    }
  }

  private func start(_ origin: String, immediately: Bool) {
    stop(origin)
    guard active else { return }
    let id = UUID()
    probes[origin] = (id, Task { [weak self] in await self?.run(origin, id: id, immediately: immediately) })
  }

  private func run(_ origin: String, id: UUID, immediately: Bool) async {
    var backoff = ServerBackoff()
    var waits = !immediately
    while probes[origin]?.id == id {
      let began = clock()
      if waits {
        do { try await sleep(backoff.next(retryAfter: retryAfter[origin], jitter: jitter())) } catch { return }
        guard probes[origin]?.id == id else { return }
      }
      waits = true
      checking.insert(origin)
      let started = clock()
      let signal = await probe(origin)
      guard probes[origin]?.id == id else { return }
      checking.remove(origin)
      outages[origin]?.waited += (clock() - began) / .seconds(1)
      switch signal {
      case .answered?:
        guard let seen = seen[origin], started <= seen else { return recover(origin, now: clock()) }
      case let away?: note(away, origin: origin, now: clock())
      case nil: continue
      }
    }
  }

  private static let ask: @Sendable (String) async -> ServerSignal? = { origin in
    guard let url = URL(string: origin) else { return nil }
    return await AgnesAPI(origin: url, token: nil, timeout: 15).alive()
  }
}

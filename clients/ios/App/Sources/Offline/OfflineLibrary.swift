import Foundation
import LocalAuthentication
import Network
import Observation
import UIKit

struct OfflineCopy: Equatable, Sendable {
  let manifest: OfflineManifest
  let access: OfflineAccess
  var outdated = false
}

enum OfflineActivity: Equatable, Sendable {
  case saving
  case refused(OfflineRefusal)
}

enum OfflineCheck: Equatable, Sendable {
  case none
  case current
  case outdated
  case removed
  case turnedOff
  case suspended
  case unavailable
  case rateLimited
  case unreadable
  case unauthorized
  case closed
}

struct OfflineAsk: Equatable, Sendable {
  let origin: String
  let opening: UUID
  let turnedOff: Int
}

struct OfflineNetwork: Equatable, Sendable {
  var reachable = true
  var constrained = false
  var expensive = false

  var allowsRefresh: Bool { reachable && !constrained && !expensive }
}

extension OfflineDevice {
  static let system = OfflineDevice(
    now: { Date() },
    hasPasscode: { LAContext().canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) },
    freeBytes: {
      let values = try? URL(fileURLWithPath: NSHomeDirectory())
        .resourceValues(forKeys: [.volumeAvailableCapacityForImportantUsageKey])
      return values?.volumeAvailableCapacityForImportantUsage
    })
}

@MainActor
@Observable
final class OfflineLibrary {
  static let checkInterval: TimeInterval = 60 * 60
  static let defaultBackoff: TimeInterval = 5 * 60
  static let markInterval: TimeInterval = 5 * 60
  static let openInterval: TimeInterval = 5 * 60
  static let unreadableInterval: TimeInterval = 60 * 60

  private struct Shelf {
    let account: Account
    let api: AgnesAPI
    let scope: OfflineScope
    let opening: UUID
    var manifests: [String: OfflineManifest]
    var marks: [String: Date]
    var activity: [String: OfflineActivity] = [:]
    var backoffUntil: Date?
    var unreadableUntil: [String: Date] = [:]
    var outdated: Set<String> = []
    var loaded = false
    var offered: Bool?
    var signInEnds: Date?
    var restUntil: [String: Date] = [:]
    var turnedOff = 0

    var ask: OfflineAsk { OfflineAsk(origin: account.origin, opening: opening, turnedOff: turnedOff) }
  }

  private var shelves: [String: Shelf] = [:]
  private(set) var network = OfflineNetwork()
  private(set) var revision = 0
  @ObservationIgnored private let store: OfflineStore
  @ObservationIgnored private let device: OfflineDevice
  @ObservationIgnored private let backend: (AgnesAPI) -> any OfflineBackend
  @ObservationIgnored private let fetcher: () -> any OfflineFetching
  @ObservationIgnored private let replay: OfflineReplay
  @ObservationIgnored private var tail: Task<Void, Never>?
  @ObservationIgnored private var captures: [String: [String: Task<Void, Never>]] = [:]
  @ObservationIgnored private var sweeping: Task<Void, Never>?
  @ObservationIgnored private var monitor: NWPathMonitor?
  @ObservationIgnored private var loads: [String: Task<Void, Never>] = [:]
  @ObservationIgnored private var deadline: Task<Void, Never>?
  @ObservationIgnored private var notices: [any NSObjectProtocol] = []
  @ObservationIgnored private let sleep: @Sendable (TimeInterval) async -> Void
  @ObservationIgnored private let total: Int
  @ObservationIgnored private let lowPower: () -> Bool
  @ObservationIgnored var onLoaded: (Account) -> Void = { _ in }
  @ObservationIgnored var onUnauthorized: (Account) -> Void = { _ in }
  @ObservationIgnored var onReconnect: () -> Void = {}

  init(
    store: OfflineStore = OfflineStore(), device: OfflineDevice = .system,
    backend: ((AgnesAPI) -> any OfflineBackend)? = nil, fetcher: (() -> any OfflineFetching)? = nil,
    replay: OfflineReplay? = nil, lowPower: (() -> Bool)? = nil, total: Int = OfflineLimits.total,
    sleep: @escaping @Sendable (TimeInterval) async -> Void = { try? await Task.sleep(for: .seconds($0)) }
  ) {
    self.sleep = sleep
    self.total = total
    self.lowPower = lowPower ?? { ProcessInfo.processInfo.isLowPowerModeEnabled }
    self.store = store
    self.device = device
    self.backend = backend ?? { $0 }
    self.fetcher = fetcher ?? { ReaderFetcher() }
    self.replay = replay ?? { await OfflineReplayer.run($0) }
  }

  func sweep(keeping accounts: [Account]) {
    store.sweep(keeping: accounts.map(\.session))
  }

  func begin(_ account: Account) {
    guard let api = AppModel.api(for: account) else { return }
    cancelCaptures(account.origin)
    let shelf = Shelf(
      account: account, api: api, scope: store.scope(for: account.session), opening: UUID(), manifests: [:], marks: [:],
      signInEnds: AppModel.expiry(account.session))
    shelves[account.origin] = shelf
    load(shelf)
  }

  private func load(_ shelf: Shelf) {
    let origin = shelf.account.origin
    let scope = shelf.scope
    loads[origin] = Task { [weak self] in
      var read: OfflineShelfFiles?
      var ask: OfflineAsk?
      repeat {
        ask = self?.ask(origin)
        read = await Task.detached { try? scope.load() }.value
      } while ask != self?.ask(origin)
      guard let self, self.current(shelf), let files = read else { return }
      if self.shelves[origin]?.offered == false {
        self.shelves[origin]?.loaded = files.complete
        await self.turnOff(shelf)
        return
      }
      let manifests = Dictionary(files.manifests.map { ($0.artifactID, $0) }, uniquingKeysWith: { first, _ in first })
      self.shelves[origin]?.manifests = manifests
      self.shelves[origin]?.marks = files.marks
      self.shelves[origin]?.loaded = files.complete
      self.tick(origin)
      self.onLoaded(shelf.account)
    }
  }

  func ready(_ origin: String) async { await loads[origin]?.value }

  func reloadUnavailable() {
    for shelf in shelves.values where !shelf.loaded { load(shelf) }
  }

  func end(origin: String, keeping session: AuthSession? = nil) {
    store.purge(origin: origin, keeping: session)
    cancelCaptures(origin)
    loads.removeValue(forKey: origin)?.cancel()
    shelves[origin] = nil
  }

  private func cancelCaptures(_ origin: String) {
    for task in captures.removeValue(forKey: origin)?.values.map({ $0 }) ?? [] { task.cancel() }
  }

  func startMonitoring() {
    guard monitor == nil else { return }
    let monitor = NWPathMonitor()
    monitor.pathUpdateHandler = { [weak self] path in
      let network = OfflineNetwork(
        reachable: path.status == .satisfied, constrained: path.isConstrained, expensive: path.isExpensive)
      Task { @MainActor in self?.apply(network) }
    }
    monitor.start(queue: DispatchQueue(label: "agnes-offline-network"))
    self.monitor = monitor
    observe(UIApplication.protectedDataDidBecomeAvailableNotification) { $0.reloadUnavailable() }
    for name in [UIApplication.significantTimeChangeNotification, .NSSystemClockDidChange] {
      observe(name) { $0.reassess() }
    }
  }

  private func observe(_ name: Notification.Name, _ act: @escaping @MainActor (OfflineLibrary) -> Void) {
    notices.append(
      NotificationCenter.default.addObserver(forName: name, object: nil, queue: .main) { [weak self] _ in
        MainActor.assumeIsolated { if let self { act(self) } }
      })
  }

  func reassess() {
    for origin in shelves.keys { tick(origin) }
    revision += 1
  }

  func enterBackground() {
    for origin in shelves.keys { tick(origin, always: true) }
  }

  private func arm() {
    deadline?.cancel()
    let now = device.now()
    let next = shelves.values
      .flatMap { $0.manifests.values.map(OfflineAccess.deadline) + [$0.signInEnds].compactMap { $0 } }
      .filter { $0 > now }.min()
    guard let next else { return }
    let sleep = sleep
    deadline = Task { [weak self] in
      await sleep(next.timeIntervalSince(now))
      guard !Task.isCancelled else { return }
      self?.reassess()
    }
  }

  func apply(_ network: OfflineNetwork) {
    let reconnected = network.reachable && !self.network.reachable
    self.network = network
    if reconnected { onReconnect() }
  }

  func copy(_ artifactID: String, origin: String) -> OfflineCopy? {
    _ = revision
    guard let shelf = shelves[origin], let manifest = shelf.manifests[artifactID] else { return nil }
    return OfflineCopy(
      manifest: manifest, access: access(manifest, shelf: shelf),
      outdated: shelf.outdated.contains(artifactID))
  }

  private func access(_ manifest: OfflineManifest, shelf: Shelf) -> OfflineAccess {
    let now = device.now()
    let mark = shelf.marks[manifest.copyID]
    if let ends = shelf.signInEnds, ends <= max(now, mark ?? now) { return .signIn }
    return OfflineAccess.of(manifest, seen: mark, now: now)
  }

  func copies(origin: String) -> [OfflineCopy] {
    (shelves[origin]?.manifests.keys.map { $0 } ?? []).compactMap { copy($0, origin: origin) }
      .sorted { $0.manifest.savedAt > $1.manifest.savedAt }
  }

  func offered(_ origin: String) -> Bool? { shelves[origin]?.offered }

  func offersSaving(_ artifactID: String, origin: String) -> Bool {
    offered(origin) == true || copy(artifactID, origin: origin) != nil
      || activity(artifactID, origin: origin) == .saving
  }

  func listsSaved(_ origin: String) -> Bool {
    offered(origin) == true || !copies(origin: origin).isEmpty
  }

  func ask(_ origin: String) -> OfflineAsk? { shelves[origin]?.ask }

  func heard(_ offered: Bool?, _ ask: OfflineAsk?) async {
    guard let ask, let shelf = shelves[ask.origin], shelf.opening == ask.opening else { return }
    if offered == false {
      shelves[ask.origin]?.offered = false
      shelves[ask.origin]?.turnedOff += 1
      await turnOff(shelf)
    } else if shelf.turnedOff == ask.turnedOff {
      shelves[ask.origin]?.offered = offered
    }
  }

  private func turnOff(_ shelf: Shelf) async {
    let origin = shelf.account.origin
    let scope = shelf.scope
    scope.advancePolicies()
    cancelCaptures(origin)
    shelves[origin]?.manifests = [:]
    shelves[origin]?.marks = [:]
    shelves[origin]?.outdated = []
    shelves[origin]?.unreadableUntil = [:]
    shelves[origin]?.activity = shelf.activity.filter { $0.value != .saving }
    arm()
    await Task.detached { scope.removeAll() }.value
  }

  func activity(_ artifactID: String, origin: String) -> OfflineActivity? {
    shelves[origin]?.activity[artifactID]
  }

  func readerHosts(origin: String) -> Set<String> {
    Set((shelves[origin]?.manifests.values.map { $0 } ?? []).compactMap { ArtifactReading.readerHost($0.facts.readerURL) })
  }

  func content(_ artifactID: String, pageID: String?, origin: String) -> OfflineContent? {
    tick(origin)
    guard let copy = copy(artifactID, origin: origin), copy.access == .open else { return nil }
    return shelves[origin]?.scope.content(copy.manifest, pageID: pageID)
  }

  func route(for link: ArtifactLink, origin: String) -> ArtifactRoute? {
    guard let shelf = shelves[origin] else { return nil }
    let manifest: OfflineManifest?
    switch link.ref {
    case .id(let id): manifest = shelf.manifests[id]
    case .share(let share): manifest = shelf.manifests.values.first { $0.facts.shareID == share }
    case .words: manifest = nil
    }
    guard let manifest, let document = manifest.document(ref: link.pageID),
      link.version == nil || link.version == document.version,
      copy(manifest.artifactID, origin: origin)?.access == .open
    else { return nil }
    return ArtifactRoute(
      id: manifest.artifactID, title: manifest.facts.title, pageID: document.pageID, fragment: link.fragment,
      version: link.version, comment: link.comment)
  }

  func save(_ artifactID: String, origin: String) {
    guard let shelf = shelves[origin], shelf.loaded, shelf.offered == true, shelf.activity[artifactID] != .saving else { return }
    startCapture(artifactID, shelf: shelf, kind: .manual, reuse: false, asked: true)
  }

  func stopSaving(_ artifactID: String, origin: String) {
    captures[origin]?.removeValue(forKey: artifactID)?.cancel()
    if shelves[origin]?.activity[artifactID] == .saving { shelves[origin]?.activity[artifactID] = nil }
  }

  func remove(_ artifactID: String, origin: String) {
    stopSaving(artifactID, origin: origin)
    guard let shelf = shelves[origin] else { return }
    shelf.scope.advancePolicy(artifactID)
    shelf.scope.remove(artifactID: artifactID)
    drop(artifactID, origin: origin)
  }

  private func drop(_ artifactID: String, origin: String) {
    guard let copyID = shelves[origin]?.manifests.removeValue(forKey: artifactID)?.copyID else { return }
    shelves[origin]?.marks[copyID] = nil
    shelves[origin]?.outdated.remove(artifactID)
    saveMarks(origin)
    arm()
  }

  private func saveMarks(_ origin: String) {
    if let shelf = shelves[origin], shelf.loaded { shelf.scope.saveMarks(shelf.marks) }
  }

  private func backedOff(_ shelf: Shelf) -> Bool {
    shelf.backoffUntil.map { device.now() < $0 } ?? false
  }

  private func current(_ shelf: Shelf) -> Bool {
    shelves[shelf.account.origin]?.opening == shelf.opening && shelf.scope.isOpen
  }

  private func startCapture(_ artifactID: String, shelf: Shelf, kind: OfflineKind, reuse: Bool, asked: Bool) {
    let origin = shelf.account.origin
    guard captures[origin]?[artifactID] == nil else { return }
    guard !backedOff(shelf) else {
      shelves[origin]?.activity[artifactID] = .refused(.busy)
      return
    }
    shelves[origin]?.activity[artifactID] = .saving
    let previous = tail
    let task = Task { [weak self] in
      await previous?.value
      guard !Task.isCancelled else { return }
      await self?.runCapture(artifactID, shelf: shelf, kind: kind, reuse: reuse, asked: asked)
    }
    captures[origin, default: [:]][artifactID] = task
    tail = task
  }

  private func runCapture(_ artifactID: String, shelf: Shelf, kind: OfflineKind, reuse: Bool, asked: Bool) async {
    guard current(shelf) else { return }
    let origin = shelf.account.origin
    guard let latest = shelves[origin], !backedOff(latest) else {
      captures[origin]?[artifactID] = nil
      shelves[origin]?.activity[artifactID] = .refused(.busy)
      return
    }
    let ask = latest.ask
    let fetcher = fetcher()
    defer { fetcher.finish() }
    let base = shelves[origin]?.manifests[artifactID]
    let capture = OfflineCapture(
      artifactID: artifactID, origin: origin, kind: base?.kind == .manual ? .manual : kind, base: base, reuse: reuse,
      scope: shelf.scope, backend: backend(shelf.api), fetcher: fetcher, device: device, replay: replay,
      total: total, policy: shelf.scope.policy(artifactID))
    let outcome: Result<OfflineManifest, Error>
    do {
      outcome = .success(try await Task.detached { [capture] in try await capture.run() }.cancellable())
    } catch {
      outcome = .failure(error)
    }
    guard current(shelf) else { return }
    let cancelled = Task.isCancelled
    if !cancelled { captures[origin]?[artifactID] = nil }
    switch outcome {
    case .success(let manifest):
      if !cancelled { shelves[origin]?.activity[artifactID] = nil }
      let scope = shelf.scope
      let files = await Task.detached { try? scope.load() }.value
      guard current(shelf), shelves[origin]?.turnedOff == ask.turnedOff, files?.manifests.contains(where: { $0.copyID == manifest.copyID }) == true else { return }
      if cancelled, base == nil {
        shelf.scope.remove(artifactID: artifactID)
      } else {
        adopt(manifest, origin: origin)
        if shelf.scope.policy(artifactID) != capture.policy { await suspend(artifactID, origin: origin) }
      }
    case .failure(let error):
      let failure = OfflineFailure.of(error)
      if failure == .refused(.turnedOff) { await heard(false, ask) }
      guard !cancelled, current(shelf) else { return }
      if failure == .refused(.lessComplete) {
        shelves[origin]?.outdated.insert(artifactID)
        shelves[origin]?.restUntil[artifactID] = device.now().addingTimeInterval(Self.checkInterval)
      }
      let quiet = failure == .refused(.lessComplete) && !asked
      shelves[origin]?.activity[artifactID] = quiet ? nil : failure.refusal.map(OfflineActivity.refused)
      handle(failure, artifactID: artifactID, shelf: shelf)
      if failure == .refused(.notOffered) { await heard(nil, ask) }
    }
  }

  private func handle(_ failure: OfflineFailure, artifactID: String, shelf: Shelf) {
    let origin = shelf.account.origin
    switch failure {
    case .unauthorized:
      onUnauthorized(shelf.account)
    case .denied, .refused(.password), .refused(.liveData), .refused(.sheet), .refused(.trashed), .refused(.expired),
      .refused(.noVersion):
      shelf.scope.advancePolicy(artifactID)
      shelf.scope.remove(artifactID: artifactID)
      drop(artifactID, origin: origin)
    case .rateLimited(let seconds):
      shelves[origin]?.backoffUntil = device.now().addingTimeInterval(max(60, seconds.map(Double.init) ?? Self.defaultBackoff))
    default:
      break
    }
  }

  private func adopt(_ manifest: OfflineManifest, origin: String) {
    if let old = shelves[origin]?.manifests[manifest.artifactID]?.copyID { shelves[origin]?.marks[old] = nil }
    shelves[origin]?.manifests[manifest.artifactID] = manifest
    shelves[origin]?.outdated.remove(manifest.artifactID)
    mark(manifest.copyID, at: manifest.checkedAt, origin: origin)
  }

  private func mark(_ copyID: String, at date: Date, origin: String) {
    shelves[origin]?.marks[copyID] = date
    saveMarks(origin)
    arm()
  }

  func tick(_ origin: String, always: Bool = false) {
    guard let shelf = shelves[origin], shelf.loaded, shelf.scope.isOpen else { return }
    let now = device.now()
    var changed = false
    for manifest in shelf.manifests.values {
      if OfflineAccess.of(manifest, seen: shelf.marks[manifest.copyID], now: now) == .overdue {
        shelf.scope.remove(artifactID: manifest.artifactID)
        drop(manifest.artifactID, origin: origin)
        continue
      }
      let known = shelf.marks[manifest.copyID] ?? manifest.checkedAt
      guard now.timeIntervalSince(known) >= (always ? 1 : Self.markInterval) else { continue }
      shelves[origin]?.marks[manifest.copyID] = now
      changed = true
    }
    if changed { saveMarks(origin) }
    arm()
  }

  func verifyDue() async {
    if let sweeping { return await sweeping.value }
    let run = Task {
      for origin in shelves.keys.sorted() { await verifyDue(origin) }
    }
    sweeping = run
    await run.value
    sweeping = nil
  }

  private func verifyDue(_ origin: String) async {
    await ready(origin)
    tick(origin)
    guard let opening = shelves[origin]?.opening else { return }
    let now = device.now()
    for copy in copies(origin: origin) {
      let age = now.timeIntervalSince(copy.manifest.checkedAt)
      let refresh = copy.outdated && mayRefresh && !rests(copy.manifest.artifactID, origin: origin)
      guard copy.access != .open || age >= Self.checkInterval || age < 0 || refresh else { continue }
      guard shelves[origin]?.opening == opening else { return }
      switch await verify(copy.manifest.artifactID, origin: origin) {
      case .unavailable, .rateLimited, .unauthorized, .closed: return
      default: continue
      }
    }
  }

  @discardableResult
  func verify(_ artifactID: String, origin: String) async -> OfflineCheck {
    guard let shelf = shelves[origin], let before = shelf.manifests[artifactID] else { return .none }
    if backedOff(shelf) { return .rateLimited }
    if let until = shelf.unreadableUntil[artifactID], device.now() < until { return .unreadable }
    let ask = shelf.ask
    let generation = shelf.scope.policy(artifactID)
    let outcome: Result<OfflineCapture.Policy, Error>
    do {
      outcome = .success(try await OfflineCapture.policy(artifactID, backend: backend(shelf.api)))
    } catch {
      outcome = .failure(error)
    }
    guard current(shelf) else { return .closed }
    switch outcome {
    case .success(let found): await heard(found.offered ? true : nil, ask)
    case .failure(let error) where OfflineFailure.of(error) == .refused(.turnedOff):
      await heard(false, ask)
      return .turnedOff
    default: break
    }
    guard let saved = shelves[origin]?.manifests[artifactID] else { return .none }
    guard saved.copyID == before.copyID else { return .current }
    let stricter = switch outcome {
    case .success(let found): found.facts.refusal(now: device.now()) != nil
    case .failure(let error): OfflineFailure.of(error) == .denied
    }
    guard stricter || shelf.scope.policy(artifactID) == generation else { return .none }
    let policy: OfflineCapture.Policy
    switch outcome {
    case .success(let found): policy = found
    case .failure(let error):
      let failure = OfflineFailure.of(error)
      handle(failure, artifactID: artifactID, shelf: shelf)
      switch failure {
      case .unauthorized: return .unauthorized
      case .denied: return .removed
      case .rateLimited: return .rateLimited
      case .unreadable:
        shelves[origin]?.unreadableUntil[artifactID] = device.now().addingTimeInterval(Self.unreadableInterval)
        return .unreadable
      case .closed: return .closed
      case .unavailable, .refused: return .unavailable
      }
    }
    if policy.facts.refusal(now: device.now()) != nil {
      forget(artifactID, shelf: shelf)
      return .removed
    }
    let head = policy.facts.headVersion ?? 0
    guard let home = saved.document(pageID: nil), saved.facts.sameSharing(as: policy.facts), head >= home.version else {
      await suspend(artifactID, origin: origin)
      if policy.offered { refresh(artifactID, origin: origin, kind: saved.kind, reuse: false) }
      return .suspended
    }
    let pages = Dictionary(
      policy.pages.filter(\.savable).map { ($0.id, $0.version) }, uniquingKeysWith: { first, _ in first })
    let kept = saved.documents.filter { document in
      guard let id = document.pageID else { return true }
      return pages[id].map { $0 >= document.version } ?? false
    }
    var checked = OfflineManifest(
      copyID: saved.copyID, kind: saved.kind, facts: policy.facts, readerOrigin: saved.readerOrigin,
      savedAt: saved.savedAt, checkedAt: saved.checkedAt, documents: kept, gaps: saved.gaps, suspended: saved.suspended, homeID: saved.homeID,
      aliases: saved.aliases.filter { alias in
        alias.value == OfflineManifest.home || kept.contains { $0.pageID == alias.value }
      })
    if kept.count == saved.documents.count, saved.facts == policy.facts { checked = saved }
    if policy.offered {
      checked.checkedAt = device.now()
      checked.suspended = false
    } else {
      shelves[origin]?.unreadableUntil[artifactID] = device.now().addingTimeInterval(Self.unreadableInterval)
      if checked == saved { return .unreadable }
    }
    switch await write(checked, shelf: shelf, policy: generation) {
    case .written: break
    case .closed: return .closed
    case .changed: return .none
    case .failed:
      forget(artifactID, shelf: shelf)
      return .removed
    }
    guard shelf.scope.policy(artifactID) == generation, shelves[origin]?.manifests[artifactID]?.copyID == checked.copyID
    else { return .none }
    shelves[origin]?.manifests[artifactID] = checked
    guard policy.offered else {
      arm()
      return .unreadable
    }
    mark(checked.copyID, at: checked.checkedAt, origin: origin)
    let savedPages = Dictionary(
      kept.compactMap { document in document.pageID.map { ($0, document.version) } }, uniquingKeysWith: { first, _ in first })
    let stale = head != home.version || (saved.kind == .manual ? savedPages != pages : savedPages.contains { pages[$0] != $1 })
    guard stale else { return .current }
    refresh(artifactID, origin: origin, kind: saved.kind, reuse: true)
    return .outdated
  }

  func isRecent(_ artifactID: String, origin: String) -> Bool {
    guard let copy = copy(artifactID, origin: origin), copy.access == .open else { return false }
    return (0..<Self.openInterval).contains(device.now().timeIntervalSince(copy.manifest.checkedAt))
  }

  func suspend(_ artifactID: String, origin: String) async {
    guard let shelf = shelves[origin], var manifest = shelf.manifests[artifactID] else { return }
    shelf.scope.advancePolicy(artifactID)
    manifest.suspended = true
    shelves[origin]?.manifests[artifactID] = manifest
    while true {
      let generation = shelf.scope.policy(artifactID)
      switch await write(manifest, shelf: shelf, policy: generation) {
      case .written, .closed:
        return
      case .changed:
        guard shelf.scope.policy(artifactID) != generation, let latest = shelves[origin]?.manifests[artifactID],
          latest.suspended
        else { return }
        manifest = latest
      case .failed:
        forget(artifactID, shelf: shelf)
        return
      }
    }
  }

  private enum Written: Sendable {
    case written
    case changed
    case closed
    case failed
  }

  private func write(_ manifest: OfflineManifest, shelf: Shelf, policy: Int) async -> Written {
    let scope = shelf.scope
    let written = await Task.detached { () -> Written in
      do {
        try scope.update(manifest, policy: policy)
        return .written
      } catch OfflineStoreError.closed {
        return .closed
      } catch OfflineStoreError.changed, OfflineStoreError.superseded {
        return .changed
      } catch {
        return .failed
      }
    }.value
    return current(shelf) ? written : .closed
  }

  private var mayRefresh: Bool { network.allowsRefresh && !lowPower() }

  private func forget(_ artifactID: String, shelf: Shelf) {
    shelf.scope.advancePolicy(artifactID)
    shelf.scope.remove(artifactID: artifactID)
    drop(artifactID, origin: shelf.account.origin)
  }

  private func refresh(_ artifactID: String, origin: String, kind: OfflineKind, reuse: Bool) {
    guard let shelf = shelves[origin] else { return }
    let locked = shelf.manifests[artifactID]?.suspended ?? false
    guard mayRefresh, !backedOff(shelf), locked || !rests(artifactID, origin: origin) else {
      shelves[origin]?.outdated.insert(artifactID)
      return
    }
    startCapture(artifactID, shelf: shelf, kind: kind, reuse: reuse, asked: false)
  }

  private func rests(_ artifactID: String, origin: String) -> Bool {
    shelves[origin]?.restUntil[artifactID].map { device.now() < $0 } ?? false
  }

  func waitForCaptures() async {
    while let task = tail {
      await task.value
      if task == tail { return }
    }
  }
}

extension Task where Failure == Error, Success: Sendable {
  func cancellable() async throws -> Success {
    try await withTaskCancellationHandler {
      try await value
    } onCancel: {
      cancel()
    }
  }
}

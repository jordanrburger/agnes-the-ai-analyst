import Foundation
import LocalAuthentication
import Network
import Observation

struct OfflineCopy: Equatable, Sendable {
  let manifest: OfflineManifest
  let access: OfflineAccess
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
  case unavailable
  case rateLimited
  case unreadable
  case unauthorized
  case closed
}

struct OfflineNetwork: Equatable, Sendable {
  var reachable = true
  var constrained = false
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

  private struct Shelf {
    let account: Account
    let api: AgnesAPI
    let scope: OfflineScope
    let opening: UUID
    var manifests: [String: OfflineManifest]
    var marks: [String: Date]
    var activity: [String: OfflineActivity] = [:]
    var backoffUntil: Date?
  }

  private var shelves: [String: Shelf] = [:]
  private(set) var network = OfflineNetwork()
  @ObservationIgnored private let store: OfflineStore
  @ObservationIgnored private let device: OfflineDevice
  @ObservationIgnored private let backend: (AgnesAPI) -> any OfflineBackend
  @ObservationIgnored private let fetcher: () -> any OfflineFetching
  @ObservationIgnored private let replay: OfflineReplay
  @ObservationIgnored private var tail: Task<Void, Never>?
  @ObservationIgnored private var captures: [String: [String: Task<Void, Never>]] = [:]
  @ObservationIgnored private var sweeping: Task<Void, Never>?
  @ObservationIgnored private var monitor: NWPathMonitor?
  @ObservationIgnored var onUnauthorized: (Account) -> Void = { _ in }
  @ObservationIgnored var onReconnect: () -> Void = {}

  init(
    store: OfflineStore = OfflineStore(), device: OfflineDevice = .system,
    backend: ((AgnesAPI) -> any OfflineBackend)? = nil, fetcher: (() -> any OfflineFetching)? = nil,
    replay: OfflineReplay? = nil
  ) {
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
    let scope = store.scope(for: account.session)
    let manifests = Dictionary(scope.load().map { ($0.artifactID, $0) }, uniquingKeysWith: { first, _ in first })
    shelves[account.origin] = Shelf(
      account: account, api: api, scope: scope, opening: UUID(), manifests: manifests, marks: scope.marks())
    tick(account.origin)
  }

  func end(origin: String, keeping session: AuthSession? = nil) {
    store.purge(origin: origin, keeping: session)
    cancelCaptures(origin)
    shelves[origin] = nil
  }

  private func cancelCaptures(_ origin: String) {
    for task in captures.removeValue(forKey: origin)?.values.map({ $0 }) ?? [] { task.cancel() }
  }

  func startMonitoring() {
    guard monitor == nil else { return }
    let monitor = NWPathMonitor()
    monitor.pathUpdateHandler = { [weak self] path in
      let network = OfflineNetwork(reachable: path.status == .satisfied, constrained: path.isConstrained)
      Task { @MainActor in self?.apply(network) }
    }
    monitor.start(queue: DispatchQueue(label: "agnes-offline-network"))
    self.monitor = monitor
  }

  func apply(_ network: OfflineNetwork) {
    let reconnected = network.reachable && !self.network.reachable
    self.network = network
    if reconnected { onReconnect() }
  }

  func copy(_ artifactID: String, origin: String) -> OfflineCopy? {
    guard let shelf = shelves[origin], let manifest = shelf.manifests[artifactID] else { return nil }
    return OfflineCopy(
      manifest: manifest, access: OfflineAccess.of(manifest, seen: shelf.marks[manifest.copyID], now: device.now()))
  }

  func copies(origin: String) -> [OfflineCopy] {
    (shelves[origin]?.manifests.keys.map { $0 } ?? []).compactMap { copy($0, origin: origin) }
      .sorted { $0.manifest.savedAt > $1.manifest.savedAt }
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
    let pageID = link.pageID == "home" ? nil : link.pageID
    guard let manifest, let document = manifest.document(pageID: pageID),
      link.version == nil || link.version == document.version,
      copy(manifest.artifactID, origin: origin)?.access == .open
    else { return nil }
    return ArtifactRoute(
      id: manifest.artifactID, title: manifest.facts.title, pageID: pageID, fragment: link.fragment,
      version: link.version, comment: link.comment)
  }

  func save(_ artifactID: String, origin: String) {
    guard let shelf = shelves[origin], shelf.activity[artifactID] != .saving else { return }
    startCapture(artifactID, shelf: shelf, kind: .manual, reuse: false)
  }

  func stopSaving(_ artifactID: String, origin: String) {
    captures[origin]?.removeValue(forKey: artifactID)?.cancel()
    if shelves[origin]?.activity[artifactID] == .saving { shelves[origin]?.activity[artifactID] = nil }
  }

  func remove(_ artifactID: String, origin: String) {
    stopSaving(artifactID, origin: origin)
    guard let shelf = shelves[origin] else { return }
    shelf.scope.remove(artifactID: artifactID)
    drop(artifactID, origin: origin)
  }

  private func drop(_ artifactID: String, origin: String) {
    guard let copyID = shelves[origin]?.manifests.removeValue(forKey: artifactID)?.copyID else { return }
    shelves[origin]?.marks[copyID] = nil
    if let shelf = shelves[origin] { shelf.scope.saveMarks(shelf.marks) }
  }

  private func current(_ shelf: Shelf) -> Bool {
    shelves[shelf.account.origin]?.opening == shelf.opening && shelf.scope.isOpen
  }

  private func startCapture(_ artifactID: String, shelf: Shelf, kind: OfflineKind, reuse: Bool) {
    let origin = shelf.account.origin
    guard captures[origin]?[artifactID] == nil else { return }
    shelves[origin]?.activity[artifactID] = .saving
    let previous = tail
    let id = UUID()
    let task = Task { [weak self] in
      await previous?.value
      guard !Task.isCancelled else { return }
      await self?.runCapture(artifactID, shelf: shelf, kind: kind, reuse: reuse, id: id)
    }
    captures[origin, default: [:]][artifactID] = task
    tail = task
  }

  private func runCapture(_ artifactID: String, shelf: Shelf, kind: OfflineKind, reuse: Bool, id: UUID) async {
    guard current(shelf) else { return }
    let origin = shelf.account.origin
    let fetcher = fetcher()
    defer { fetcher.finish() }
    let base = shelves[origin]?.manifests[artifactID]
    let capture = OfflineCapture(
      artifactID: artifactID, origin: origin, kind: base?.kind == .manual ? .manual : kind, base: base, reuse: reuse,
      scope: shelf.scope, backend: backend(shelf.api), fetcher: fetcher, device: device, replay: replay)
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
      guard shelf.scope.load().contains(where: { $0.copyID == manifest.copyID }) else { return }
      if cancelled, base == nil {
        shelf.scope.remove(artifactID: artifactID)
      } else {
        adopt(manifest, origin: origin)
      }
    case .failure(let error):
      guard !cancelled else { return }
      let failure = OfflineFailure.of(error)
      shelves[origin]?.activity[artifactID] = failure.refusal.map(OfflineActivity.refused)
      handle(failure, artifactID: artifactID, shelf: shelf)
    }
  }

  private func handle(_ failure: OfflineFailure, artifactID: String, shelf: Shelf) {
    let origin = shelf.account.origin
    switch failure {
    case .unauthorized:
      onUnauthorized(shelf.account)
    case .denied, .refused(.password), .refused(.liveData), .refused(.sheet), .refused(.trashed), .refused(.expired),
      .refused(.noVersion):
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
    mark(manifest.copyID, at: manifest.checkedAt, origin: origin)
  }

  private func mark(_ copyID: String, at date: Date, origin: String) {
    shelves[origin]?.marks[copyID] = date
    if let shelf = shelves[origin] { shelf.scope.saveMarks(shelf.marks) }
  }

  func tick(_ origin: String) {
    guard let shelf = shelves[origin], shelf.scope.isOpen else { return }
    let now = device.now()
    var changed = false
    for manifest in shelf.manifests.values {
      if OfflineAccess.of(manifest, seen: shelf.marks[manifest.copyID], now: now) == .overdue {
        shelf.scope.remove(artifactID: manifest.artifactID)
        drop(manifest.artifactID, origin: origin)
        continue
      }
      let known = shelf.marks[manifest.copyID] ?? manifest.checkedAt
      guard now.timeIntervalSince(known) >= Self.markInterval else { continue }
      shelves[origin]?.marks[manifest.copyID] = now
      changed = true
    }
    if changed, let shelf = shelves[origin] { shelf.scope.saveMarks(shelf.marks) }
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
    tick(origin)
    guard let opening = shelves[origin]?.opening else { return }
    let now = device.now()
    for copy in copies(origin: origin) {
      let age = now.timeIntervalSince(copy.manifest.checkedAt)
      guard copy.access != .open || age >= Self.checkInterval || age < 0 else { continue }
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
    if let until = shelf.backoffUntil, device.now() < until { return .rateLimited }
    let outcome: Result<OfflineCapture.Policy, Error>
    do {
      outcome = .success(try await OfflineCapture.policy(artifactID, backend: backend(shelf.api)))
    } catch {
      outcome = .failure(error)
    }
    guard current(shelf) else { return .closed }
    guard let saved = shelves[origin]?.manifests[artifactID] else { return .none }
    guard saved.copyID == before.copyID else { return .current }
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
      case .unreadable: return .unreadable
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
      forget(artifactID, shelf: shelf)
      recapture(artifactID, origin: origin, kind: saved.kind, reuse: false)
      return .removed
    }
    let pages = Dictionary(
      policy.pages.filter(\.savable).map { ($0.id, $0.version) }, uniquingKeysWith: { first, _ in first })
    let kept = saved.documents.filter { document in
      guard let id = document.pageID else { return true }
      return pages[id].map { $0 >= document.version } ?? false
    }
    var checked = OfflineManifest(
      copyID: saved.copyID, kind: saved.kind, facts: policy.facts, readerOrigin: saved.readerOrigin,
      savedAt: saved.savedAt, checkedAt: device.now(), documents: kept, gaps: saved.gaps)
    if kept.count == saved.documents.count, saved.facts == policy.facts { checked = saved }
    checked.checkedAt = device.now()
    do {
      try shelf.scope.update(checked)
    } catch OfflineStoreError.closed {
      return .closed
    } catch OfflineStoreError.changed {
      return .current
    } catch {
      forget(artifactID, shelf: shelf)
      return .removed
    }
    shelves[origin]?.manifests[artifactID] = checked
    mark(checked.copyID, at: checked.checkedAt, origin: origin)
    let savedPages = Dictionary(
      kept.compactMap { document in document.pageID.map { ($0, document.version) } }, uniquingKeysWith: { first, _ in first })
    let stale = head != home.version || (saved.kind == .manual ? savedPages != pages : savedPages.contains { pages[$0] != $1 })
    guard stale else { return .current }
    recapture(artifactID, origin: origin, kind: saved.kind, reuse: true)
    return .outdated
  }

  private func forget(_ artifactID: String, shelf: Shelf) {
    shelf.scope.remove(artifactID: artifactID)
    drop(artifactID, origin: shelf.account.origin)
  }

  private func recapture(_ artifactID: String, origin: String, kind: OfflineKind, reuse: Bool) {
    guard !network.constrained, let shelf = shelves[origin] else { return }
    startCapture(artifactID, shelf: shelf, kind: kind, reuse: reuse)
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

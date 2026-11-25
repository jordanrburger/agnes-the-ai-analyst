import Foundation
import LocalAuthentication
import Network
import Observation
import UIKit

struct OfflineCopy: Equatable, Sendable {
  let manifest: OfflineManifest
  let access: OfflineAccess
  var outdated = false
  var commentBytes = 0

  var size: Int { manifest.size + commentBytes }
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

enum OfflineObstacle: Equatable {
  case turnedOff
  case unknown
  case passcode
  case space
  case lowData
  case lowPower
}

enum OfflineKept: Equatable {
  case until(Date)
  case nextConnection
  case undated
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
  static let readInterval: TimeInterval = 5
  static let checksPerPass = 25
  static let waitingReads = 20
  static let firstBackoff: TimeInterval = 60
  static let missesBeforeRest = 3
  static let ownershipTries = 20
  static let ownershipPause: TimeInterval = 0.05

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
    var readRest: [OfflineRead: Date] = [:]
    var automaticRest: Date?
    var waiting: [Waiting] = []
    let clock = OfflineServerClock()
    var strikes: [OfflineRead: Int] = [:]
    var commentsReadAt: [String: Date] = [:]
    var commentBytes: [String: Int] = [:]
    var commentsDenied: Set<String> = []
    var spaces: [String: OfflineSpaceSave] = [:]
    var commentsOwnOnly: Set<String> = []
    var misses = 0

    var ask: OfflineAsk { OfflineAsk(origin: account.origin, opening: opening, turnedOff: turnedOff) }
  }

  private struct Waiting: Equatable {
    let read: OfflineRead
    let opened: Date
  }

  private struct Job {
    let artifactID: String
    let kind: OfflineKind
    var reuse = false
    var asked = false
    var read: OfflineRead?
    var opened: Date?
    var nested = false
    var runID: String?
    var spaceID: String?
    var limit: Int?
    var acceptsMetered = false

    var ofSpace: Bool { runID != nil }

    var isAutomatic: Bool { kind == .automatic }
  }

  private struct Running {
    let id: UUID
    let job: Job
    let fence: OfflineFence
    let task: Task<Void, Never>
    var metered: Bool?

    func stop() {
      fence.close()
      task.cancel()
    }
  }

  private struct CommentsRead {
    let origin: String
    let artifactID: String
    let task: Task<CommentListing, Error>
  }

  private var shelves: [String: Shelf] = [:]
  private(set) var network = OfflineNetwork()
  private(set) var revision = 0
  private(set) var commentsRevision = 0
  @ObservationIgnored private let store: OfflineStore
  @ObservationIgnored private let device: OfflineDevice
  @ObservationIgnored private let backend: (AgnesAPI) -> any OfflineBackend
  @ObservationIgnored private let fetcher: () -> any OfflineFetching
  @ObservationIgnored private let replay: OfflineReplay
  @ObservationIgnored private var tail: Task<Void, Never>?
  @ObservationIgnored private var spaceRuns: [String: [String: Task<Void, Never>]] = [:]
  @ObservationIgnored private var ownershipTails: [String: Task<Bool, Never>] = [:]
  @ObservationIgnored private var spaceTails: [String: Task<Void, Never>] = [:]
  @ObservationIgnored private var commentsTail: Task<Void, Never>?
  @ObservationIgnored private var commentsQueued: Set<String> = []
  @ObservationIgnored private var commentsRead: CommentsRead?
  @ObservationIgnored private var commentsFences: [String: OfflineFence] = [:]
  @ObservationIgnored private var captures: [String: [String: Running]] = [:]
  @ObservationIgnored private var foreground = true
  @ObservationIgnored private let defaults: UserDefaults
  @ObservationIgnored private let limits: OfflineShelfLimits
  @ObservationIgnored private var sweeping: Task<Void, Never>?
  @ObservationIgnored private var monitor: NWPathMonitor?
  @ObservationIgnored private var loads: [String: Task<Void, Never>] = [:]
  @ObservationIgnored private var wake: Task<Void, Never>?
  @ObservationIgnored private var deadline: Task<Void, Never>?
  @ObservationIgnored private var notices: [any NSObjectProtocol] = []
  @ObservationIgnored private let sleep: @Sendable (TimeInterval) async -> Void
  @ObservationIgnored private let total: Int
  @ObservationIgnored private let spaceBudget: Int
  @ObservationIgnored private let lowPower: () -> Bool
  @ObservationIgnored var onLoaded: (Account) -> Void = { _ in }
  @ObservationIgnored var onUnauthorized: (Account) -> Void = { _ in }
  @ObservationIgnored var onReconnect: () -> Void = {}

  init(
    store: OfflineStore = OfflineStore(), device: OfflineDevice = .system,
    backend: ((AgnesAPI) -> any OfflineBackend)? = nil, fetcher: (() -> any OfflineFetching)? = nil,
    replay: OfflineReplay? = nil, lowPower: (() -> Bool)? = nil, total: Int = OfflineLimits.total,
    spaceBudget: Int = OfflineSpaceSave.budget, limits: OfflineShelfLimits = OfflineShelfLimits(), defaults: UserDefaults = .standard,
    sleep: @escaping @Sendable (TimeInterval) async -> Void = { try? await Task.sleep(for: .seconds($0)) }
  ) {
    self.sleep = sleep
    self.total = total
    self.spaceBudget = spaceBudget
    self.limits = limits
    self.defaults = defaults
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
      self.shelves[origin]?.commentBytes = files.comments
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
    armWake()
  }

  private func cancelCaptures(_ origin: String) {
    for id in spaceRuns[origin]?.keys.map({ $0 }) ?? [] { stopSpace(id, origin: origin) }
    for running in captures.removeValue(forKey: origin)?.values.map({ $0 }) ?? [] { running.stop() }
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
    observe(.NSProcessInfoPowerStateDidChange) { $0.powerChanged() }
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

  func enterForeground() {
    foreground = true
    resumeWaiting()
  }

  func powerChanged() {
    revision += 1
    stopAutomatic()
    stopComments()
    resumeWaiting()
  }

  func enterBackground() {
    foreground = false
    stopAutomatic()
    stopComments()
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

  func kept(_ artifactID: String, origin: String) -> OfflineKept? {
    _ = revision
    guard let shelf = shelves[origin], let manifest = shelf.manifests[artifactID], manifest.kind == .automatic else {
      return nil
    }
    let dates = shelf.scope.dates
    let since = dates?.since[artifactID]
    let opened = since ?? dates?.opened[artifactID] ?? manifest.savedAt
    let now = device.now()
    if opened > now { return .undated }
    let until = opened.addingTimeInterval(limits.keep)
    if until > now { return .until(until) }
    return since == nil ? .undated : .nextConnection
  }

  func apply(_ network: OfflineNetwork) {
    let reconnected = network.reachable && !self.network.reachable
    let cheaper = self.network.expensive && !network.expensive
    self.network = network
    if cheaper { for origin in shelves.keys { shelves[origin]?.readRest = [:] } }
    stopAutomatic()
    stopComments()
    resumeWaiting()
    if reconnected { onReconnect() }
  }

  func copy(_ artifactID: String, origin: String) -> OfflineCopy? {
    _ = revision
    guard let shelf = shelves[origin], let manifest = shelf.manifests[artifactID] else { return nil }
    return OfflineCopy(
      manifest: manifest, access: access(manifest, shelf: shelf),
      outdated: shelf.outdated.contains(artifactID), commentBytes: shelf.commentBytes[manifest.copyID] ?? 0)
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

  func saved(_ origin: String) -> [OfflineCopy] { copies(origin: origin).filter { $0.manifest.kind == .manual } }

  func recent(_ origin: String) -> [OfflineCopy] {
    guard let dates = shelves[origin]?.scope.dates else { return [] }
    func opened(_ copy: OfflineCopy) -> Date { dates.opened[copy.manifest.artifactID] ?? copy.manifest.savedAt }
    return copies(origin: origin).filter { $0.manifest.kind == .automatic }.sorted { opened($0) > opened($1) }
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
    let scope = shelf.scope
    clear(shelf)
    await Task.detached { scope.removeAll() }.value
  }

  private func clear(_ shelf: Shelf) {
    let origin = shelf.account.origin
    shelf.scope.advancePolicies()
    shelf.scope.markCleared()
    cancelCaptures(origin)
    forgetWaiting(origin: origin)
    shelves[origin]?.manifests = [:]
    shelves[origin]?.marks = [:]
    shelves[origin]?.commentBytes = [:]
    shelves[origin]?.outdated = []
    shelves[origin]?.spaces = [:]
    shelves[origin]?.unreadableUntil = [:]
    shelves[origin]?.activity = shelf.activity.filter { $0.value != .saving }
    arm()
  }

  func removeAll(_ origin: String) {
    guard let shelf = shelves[origin], shelf.loaded else { return }
    clear(shelf)
    shelf.scope.removeAllLater()
  }

  func removeRecent(_ origin: String) {
    cancelAutomatic { candidate, _ in candidate == origin }
    forgetWaiting(origin: origin)
    guard let shelf = shelves[origin], shelf.loaded else { return }
    let removed = shelf.manifests.values.filter { $0.kind == .automatic && captures[origin]?[$0.artifactID] == nil }
      .map(\.artifactID)
    for id in removed {
      shelf.scope.advancePolicy(id)
      drop(id, origin: origin)
    }
    shelf.scope.removeAutomatic(Set(removed))
  }

  func usage(_ origin: String) -> OfflineUsage { 
    OfflineUsage(
      shelves[origin]?.manifests.values.map { $0 } ?? [], comments: shelves[origin]?.commentBytes ?? [:])
  }

  func savesAutomatically(_ origin: String) -> Bool {
    _ = revision
    guard let shelf = shelves[origin] else { return false }
    return defaults.object(forKey: Self.settingKey(shelf.account.session)) as? Bool ?? true
  }

  func setSavesAutomatically(_ on: Bool, origin: String) {
    guard let shelf = shelves[origin] else { return }
    defaults.set(on, forKey: Self.settingKey(shelf.account.session))
    if !on {
      cancelAutomatic { candidate, _ in candidate == origin }
      forgetWaiting(origin: origin)
    }
    revision += 1
  }

  private static func settingKey(_ session: AuthSession) -> String {
    "agnes.offline-automatic.\(CommentDraftStore.path(session.origin, CommentDraftStore.owner(of: session)))"
  }

  func offersSettings(_ origin: String) -> Bool {
    offered(origin) != false && (listsSaved(origin) || !savesAutomatically(origin))
  }

  func obstacle(_ origin: String) -> OfflineObstacle? {
    _ = revision
    guard savesAutomatically(origin) else { return nil }
    switch offered(origin) {
    case false: return .turnedOff
    case nil: return .unknown
    default: break
    }
    if !device.hasPasscode() { return .passcode }
    if (device.freeBytes() ?? 0) < OfflineLimits.freeSpace { return .space }
    if network.constrained { return .lowData }
    return lowPower() ? .lowPower : nil
  }

  private func allowsAutomatic(_ origin: String) -> Bool {
    guard let shelf = shelves[origin], current(shelf), shelf.loaded, shelf.offered == true, foreground,
      savesAutomatically(origin), network.reachable, !network.constrained, !lowPower(), !backedOff(shelf)
    else { return false }
    return device.hasPasscode()
  }

  func stayed(_ read: OfflineRead, origin: String) async {
    opened(read.artifactID, origin: origin)
    await sleep(Self.readInterval)
    guard !Task.isCancelled else { return }
    saveRead(read, origin: origin)
  }

  func opened(_ artifactID: String, origin: String) {
    guard let shelf = shelves[origin], shelf.manifests[artifactID]?.kind == .automatic else { return }
    let now = device.now()
    shelf.scope.change(saving: true) { $0.open(artifactID, at: now) }
    revision += 1
  }

  private func heardTime(_ shelf: Shelf, _ time: Date?) {
    guard let time else { return }
    shelf.clock.note(time)
    guard shelf.scope.dates?.isAnchored == false else { return }
    shelf.scope.change(saving: true) { $0.anchor(to: time) }
    revision += 1
  }

  func saveRead(_ read: OfflineRead, origin: String) {
    saveRead(Waiting(read: read, opened: device.now()), origin: origin)
  }

  private func saveRead(_ wanted: Waiting, origin: String) {
    let read = wanted.read
    guard let shelf = shelves[origin], shelf.loaded, shelf.offered == true, savesAutomatically(origin) else { return }
    guard allowsAutomatic(origin), !resting(read, shelf: shelf) else { return wait(wanted, origin: origin) }
    guard needs(read, origin: origin) else { return }
    if let running = captures[origin]?[read.artifactID] {
      if running.job.read != read { wait(wanted, origin: origin) }
      return
    }
    startCapture(Job(artifactID: read.artifactID, kind: .automatic, read: read, opened: wanted.opened), shelf: shelf)
  }

  private func wait(_ wanted: Waiting, origin: String) {
    guard var waiting = shelves[origin]?.waiting else { return }
    waiting.removeAll { $0.read.artifactID == wanted.read.artifactID && $0.read.pageID == wanted.read.pageID }
    waiting.append(wanted)
    shelves[origin]?.waiting = waiting.suffix(Self.waitingReads)
    armWake()
  }

  private func armWake() {
    wake?.cancel()
    wake = nil
    guard foreground else { return }
    let now = device.now()
    let next = shelves.values.flatMap { shelf in
      shelf.waiting.compactMap { wanted in
        [shelf.readRest[wanted.read], shelf.automaticRest, shelf.backoffUntil].compactMap { $0 }.filter { $0 > now }.max()
      }
    }.min()
    guard let next else { return }
    let sleep = sleep
    wake = Task { [weak self] in
      await sleep(next.timeIntervalSince(now))
      guard !Task.isCancelled else { return }
      self?.resumeWaiting()
    }
  }

  private func resumeWaiting() {
    for origin in shelves.keys.sorted() where allowsAutomatic(origin) { resumeWaiting(origin) { _ in true } }
    armWake()
  }

  private func resumeWaiting(_ origin: String, _ matches: (OfflineRead) -> Bool) {
    let waiting = (shelves[origin]?.waiting ?? []).filter { matches($0.read) }
    shelves[origin]?.waiting.removeAll { matches($0.read) }
    for wanted in waiting { saveRead(wanted, origin: origin) }
  }

  private func resting(_ read: OfflineRead, shelf: Shelf) -> Bool {
    let now = device.now()
    return [shelf.readRest[read], shelf.automaticRest].contains { $0.map { now < $0 } ?? false }
  }

  private func needs(_ read: OfflineRead, origin: String) -> Bool {
    guard let shelf = shelves[origin], !resting(read, shelf: shelf) else { return false }
    guard let manifest = shelf.manifests[read.artifactID] else { return true }
    guard manifest.kind == .automatic else { return false }
    guard access(manifest, shelf: shelf) == .open, let known = manifest.document(pageID: read.pageID) else { return true }
    if known.version == read.version { return known.gaps[.unchecked] != nil && !network.expensive }
    guard known.version < read.version else { return false }
    guard network.expensive, known.gaps.isEmpty else { return true }
    shelves[origin]?.outdated.insert(read.artifactID)
    return false
  }

  @discardableResult
  private func cancelAutomatic(_ matches: (String, Running) -> Bool) -> [(origin: String, job: Job)] {
    var cancelled: [(origin: String, job: Job)] = []
    for (origin, running) in captures.flatMap({ entry in entry.value.values.map { (entry.key, $0) } })
    where running.job.isAutomatic && matches(origin, running) {
      running.stop()
      captures[origin]?[running.job.artifactID] = nil
      cancelled.append((origin, running.job))
    }
    return cancelled
  }

  private func forgetWaiting(_ artifactID: String? = nil, origin: String) {
    shelves[origin]?.waiting.removeAll { artifactID == nil || $0.read.artifactID == artifactID }
    armWake()
  }

  func stopAutomatic() {
    let stopped = cancelAutomatic { origin, running in
      !allowsAutomatic(origin) || (running.metered == false && network.expensive)
    }
    for (origin, job) in stopped {
      if let wanted = waiting(job) { wait(wanted, origin: origin) }
    }
  }

  func clearRefusals(_ origin: String) {
    for (id, activity) in shelves[origin]?.activity ?? [:] where activity != .saving { shelves[origin]?.activity[id] = nil }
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
    if let manifest, manifest.opensList(link.pageID, version: link.version),
      copy(manifest.artifactID, origin: origin)?.access == .open
    {
      return ArtifactRoute(
        id: manifest.artifactID, title: manifest.facts.title, spaceIndex: true, comment: link.comment)
    }
    guard let manifest, let document = manifest.document(ref: link.pageID),
      link.version == nil || link.version == document.version,
      copy(manifest.artifactID, origin: origin)?.access == .open
    else { return nil }
    return ArtifactRoute(
      id: manifest.artifactID, title: manifest.facts.title, pageID: document.pageID, fragment: link.fragment,
      version: link.version, comment: link.comment)
  }

  func index(_ artifactID: String, origin: String) -> OfflineSpaceIndex? {
    tick(origin)
    guard let copy = copy(artifactID, origin: origin), copy.access == .open else { return nil }
    return copy.manifest.index
  }

  func spaceSave(_ spaceID: String, origin: String) -> OfflineSpaceSave? { shelves[origin]?.spaces[spaceID] }

  func dismissSpace(_ spaceID: String, origin: String) {
    if spaceRuns[origin]?[spaceID] == nil { shelves[origin]?.spaces[spaceID] = nil }
  }

  func stopSpace(_ spaceID: String, origin: String) {
    spaceRuns[origin]?.removeValue(forKey: spaceID)?.cancel()
    guard let save = shelves[origin]?.spaces[spaceID], save.isRunning else { return }
    if save.savesList {
      shelves[origin]?.spaces[spaceID]?.savesList = false
      stopSaving(spaceID, origin: origin)
    }
    for (id, state) in save.states where state == .saving {
      shelves[origin]?.spaces[spaceID]?.states[id] = .waiting
      stopSaving(id, origin: origin)
    }
    shelves[origin]?.spaces[spaceID]?.phase = .stopped(nil)
  }

  func removeSpace(_ spaceID: String, origin: String, members: Bool) {
    if members { removeMembers(spaceID, origin: origin) }
    remove(spaceID, origin: origin)
  }

  func removeMembers(_ spaceID: String, origin: String) {
    stopSpace(spaceID, origin: origin)
    let saved = savedMembers(spaceID, origin: origin)
    for id in saved { remove(id, origin: origin) }
    disown(spaceID, origin: origin)
  }

  func savedMembers(_ spaceID: String, origin: String) -> [String] {
    (shelves[origin]?.manifests.values.map { $0 } ?? [])
      .filter { $0.kind == .manual && $0.savedBySpace == [spaceID] }
      .map(\.artifactID)
  }

  private func disown(_ spaceID: String, origin: String) {
    guard let shelf = shelves[origin] else { return }
    shelves[origin]?.spaces[spaceID] = nil
    for manifest in shelf.manifests.values where manifest.savedBySpace?.contains(spaceID) == true {
      changeOwners(manifest.artifactID, shelf: shelf) { $0.subtracting([spaceID]) }
    }
  }

  @discardableResult
  private func changeOwners(
    _ artifactID: String, shelf: Shelf, _ change: @escaping (Set<String>) -> Set<String>
  ) -> Task<Bool, Never> {
    let key = "\(shelf.opening)/\(artifactID)"
    let previous = ownershipTails[key]
    let task = Task { [weak self] in
      _ = await previous?.value
      return await self?.writeOwners(artifactID, shelf: shelf, change) ?? false
    }
    ownershipTails[key] = task
    return task
  }

  private func writeOwners(
    _ artifactID: String, shelf: Shelf, _ change: (Set<String>) -> Set<String>
  ) async -> Bool {
    let origin = shelf.account.origin
    for _ in 0..<Self.ownershipTries {
      guard current(shelf), var manifest = shelves[origin]?.manifests[artifactID], manifest.kind == .manual else {
        return false
      }
      guard let spaces = manifest.savedBySpace else { return true }
      let next = change(spaces)
      guard next != spaces else { return true }
      manifest.savedBySpace = next.isEmpty ? nil : next
      shelf.scope.advancePolicy(artifactID)
      let policy = shelf.scope.policy(artifactID)
      let outcome = await write(manifest, shelf: shelf, policy: policy)
      guard outcome == .written || outcome == .changed else { return false }
      if outcome == .written, shelf.scope.policy(artifactID) == policy,
        shelves[origin]?.manifests[artifactID]?.copyID == manifest.copyID
      {
        shelves[origin]?.manifests[artifactID] = manifest
        return true
      }
      await sleep(Self.ownershipPause)
    }
    return false
  }

  func waitForOwners() async {
    for task in ownershipTails.values { _ = await task.value }
  }

  func saveSpace(_ spaceID: String, origin: String, accepting question: OfflineSpaceQuestion? = nil) {
    guard let shelf = shelves[origin], shelf.loaded, shelf.offered == true, spaceRuns[origin]?[spaceID] == nil else {
      return
    }
    var save = OfflineSpaceSave(
      acceptsMetered: shelf.spaces[spaceID]?.acceptsMetered ?? false,
      acceptsSize: shelf.spaces[spaceID]?.acceptsSize ?? false)
    if question == .metered { save.acceptsMetered = true }
    if question?.isSize == true { save.acceptsSize = true }
    save.index = shelf.spaces[spaceID]?.index
    guard !isMetered || save.acceptsMetered else {
      save.phase = .asking(.metered)
      shelves[origin]?.spaces[spaceID] = save
      return
    }
    shelves[origin]?.spaces[spaceID] = save
    let key = "\(shelf.opening)/\(spaceID)"
    let previous = spaceTails[key]
    let task = Task { [weak self] in
      await previous?.value
      guard !Task.isCancelled else { return }
      let last = await self?.runSpace(spaceID, shelf: shelf)
      guard !Task.isCancelled, let self, let last, self.current(shelf) else { return }
      self.shelves[origin]?.spaces[spaceID]?.phase = last
      self.spaceRuns[origin]?[spaceID] = nil
    }
    spaceRuns[origin, default: [:]][spaceID] = task
    spaceTails[key] = task
  }

  private var isMetered: Bool { network.expensive || network.constrained }

  private func runSpace(_ spaceID: String, shelf: Shelf) async -> OfflineSpaceSave.Phase {
    let origin = shelf.account.origin
    let backend = backend(shelf.api)
    let space: OfflineSpace
    let ask = shelves[origin]?.ask
    do {
      let terms = try await Task.detached { try await backend.offlineFacts(id: spaceID) }.value
      guard current(shelf), !Task.isCancelled else { return .stopped(nil) }
      await heard(terms.offered ? true : nil, ask)
      guard terms.offered else { return .stopped(.notOffered) }
      guard current(shelf), !Task.isCancelled else { return .stopped(nil) }
      if let refusal = terms.facts.refusal(now: device.now()), refusal != .noVersion {
        handle(.refused(refusal), artifactID: spaceID, shelf: shelf)
        return .stopped(refusal)
      }
      if let saved = shelves[origin]?.manifests[spaceID], !saved.facts.sameSharing(as: terms.facts) {
        await suspend(spaceID, origin: origin)
      }
      let found = try await Task.detached { try await backend.offlineSpace(id: spaceID) }.value
      guard let found else { return .stopped(.unknownServer) }
      space = found
    } catch {
      let failure = OfflineFailure.of(error)
      if failure == .refused(.turnedOff) { await heard(false, ask) }
      guard current(shelf), !Task.isCancelled else { return .stopped(nil) }
      handle(failure, artifactID: spaceID, shelf: shelf)
      return .stopped(failure.refusal)
    }
    guard current(shelf), !Task.isCancelled else { return .stopped(nil) }
    let items = space.index.members.filter { $0.id != spaceID }
    shelves[origin]?.spaces[spaceID]?.index = space.index.without(spaceID)
    if space.homeIsIndex, !holdsList(spaceID, space.index, origin: origin) {
      if let question = shelves[origin]?.spaces[spaceID]?.question(sizes: [], list: 0, metered: isMetered) {
        return .asking(question)
      }
      shelves[origin]?.spaces[spaceID]?.savesList = true
      let refusal = await saveNow(spaceID, run: spaceID, shelf: shelf)
      guard current(shelf), !Task.isCancelled else { return .stopped(nil) }
      shelves[origin]?.spaces[spaceID]?.savesList = false
      if refusal == .metered { return .asking(.metered) }
      if let refusal { return .stopped(refusal) }
    }
    guard !space.homeIsIndex || shelves[origin]?.manifests[spaceID]?.kind == .manual else { return .stopped(nil) }
    for item in items where isKept(item.id, origin: origin) {
      let owned = await changeOwners(item.id, shelf: shelf) { $0.union([spaceID]) }.value
      guard current(shelf), !Task.isCancelled else { return .stopped(nil) }
      if owned { setMember(.saved, item.id, spaceID, origin) }
    }
    for item in items where shelves[origin]?.spaces[spaceID]?.states[item.id] != .saved {
      guard current(shelf), !Task.isCancelled, let save = shelves[origin]?.spaces[spaceID] else { return .stopped(nil) }
      let sizes = items.compactMap { member in
        save.states[member.id] == .saved ? shelves[origin]?.manifests[member.id]?.size : nil
      }
      let list = space.homeIsIndex ? shelves[origin]?.manifests[spaceID]?.size ?? 0 : 0
      if let question = save.question(sizes: sizes, list: list, metered: isMetered) { return .asking(question) }
      let left = save.acceptsSize ? total : min(total, max(0, spaceBudget - list - sizes.reduce(0, +)))
      setMember(.saving, item.id, spaceID, origin)
      let refusal = await saveNow(item.id, run: spaceID, shelf: shelf, nested: true, limit: left)
      guard current(shelf), !Task.isCancelled else { return .stopped(nil) }
      if refusal == .metered || (refusal == .tooLarge && left < total) {
        setMember(.waiting, item.id, spaceID, origin)
        shelves[origin]?.activity[item.id] = nil
        return .asking(refusal == .metered ? .metered : .size(spaceBudget))
      }
      if let refusal {
        setMember(.refused(refusal), item.id, spaceID, origin)
        if OfflineSpaceSave.ends(refusal) { return .stopped(refusal) }
      } else {
        var owned = isKept(item.id, origin: origin)
        if owned { owned = await changeOwners(item.id, shelf: shelf) { $0.union([spaceID]) }.value }
        guard current(shelf), !Task.isCancelled else { return .stopped(nil) }
        setMember(owned ? .saved : .waiting, item.id, spaceID, origin)
      }
    }
    return .finished
  }

  private func holdsList(_ spaceID: String, _ index: OfflineSpaceIndex, origin: String) -> Bool {
    guard isKept(spaceID, origin: origin), let copy = copy(spaceID, origin: origin) else { return false }
    return copy.manifest.index == index && !copy.manifest.isPartial && !copy.outdated
  }

  private func isKept(_ artifactID: String, origin: String) -> Bool {
    guard let copy = copy(artifactID, origin: origin) else { return false }
    return copy.manifest.kind == .manual && copy.access == .open
  }

  private func setMember(_ state: OfflineMember, _ id: String, _ spaceID: String, _ origin: String) {
    shelves[origin]?.spaces[spaceID]?.states[id] = state
  }

  private func saveNow(
    _ artifactID: String, run spaceID: String, shelf: Shelf, nested: Bool = false, limit: Int? = nil
  ) async -> OfflineRefusal? {
    let origin = shelf.account.origin
    guard current(shelf), shelves[origin]?.offered == true else { return .turnedOff }
    if shelves[origin]?.activity[artifactID] != .saving { shelves[origin]?.activity[artifactID] = nil }
    let job = Job(
      artifactID: artifactID, kind: .manual, asked: true, nested: nested, runID: spaceID,
      spaceID: nested ? spaceID : nil, limit: limit,
      acceptsMetered: shelves[origin]?.spaces[spaceID]?.acceptsMetered == true)
    save(job, origin: origin)
    await captures[origin]?[artifactID]?.task.value
    guard current(shelf), case .refused(let refusal) = shelves[origin]?.activity[artifactID] else { return nil }
    return refusal
  }

  func waitForSpaces() async {
    while let task = spaceRuns.values.flatMap(\.values).first { await task.value }
  }

  func save(_ artifactID: String, origin: String, asking: Bool = false) {
    save(Job(artifactID: artifactID, kind: .manual, asked: true), origin: origin, asking: asking)
  }

  private func save(_ job: Job, origin: String, asking: Bool = false) {
    let artifactID = job.artifactID
    guard let shelf = shelves[origin], shelf.loaded, shelf.offered == true || (asking && shelf.offered == nil),
      shelf.activity[artifactID] != .saving
    else { return }
    let paused = cancelAutomatic { _, _ in true }
    startCapture(job, shelf: shelf)
    for (other, job) in paused {
      if other == origin, job.artifactID == artifactID {
        if let wanted = waiting(job) { wait(wanted, origin: origin) }
      } else if let shelf = shelves[other] {
        startCapture(job, shelf: shelf)
      }
    }
  }

  func stopSaving(_ artifactID: String, origin: String) {
    captures[origin]?.removeValue(forKey: artifactID)?.stop()
    forgetWaiting(artifactID, origin: origin)
    if shelves[origin]?.activity[artifactID] == .saving { shelves[origin]?.activity[artifactID] = nil }
  }

  func remove(_ artifactID: String, origin: String) {
    stopSpace(artifactID, origin: origin)
    stopSaving(artifactID, origin: origin)
    guard let shelf = shelves[origin] else { return }
    shelf.scope.advancePolicy(artifactID)
    shelf.scope.remove(artifactID: artifactID)
    shelves[origin]?.activity[artifactID] = nil
    disown(artifactID, origin: origin)
    drop(artifactID, origin: origin)
  }

  private func drop(_ artifactID: String, origin: String) {
    guard let copyID = shelves[origin]?.manifests.removeValue(forKey: artifactID)?.copyID else { return }
    shelves[origin]?.marks[copyID] = nil
    shelves[origin]?.commentBytes[copyID] = nil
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

  private func startCapture(_ job: Job, shelf: Shelf) {
    let origin = shelf.account.origin
    guard captures[origin]?[job.artifactID] == nil else { return }
    if !job.isAutomatic {
      guard !backedOff(shelf) else {
        shelves[origin]?.activity[job.artifactID] = .refused(.busy)
        return
      }
      shelves[origin]?.activity[job.artifactID] = .saving
    }
    let previous = tail
    let id = UUID()
    let fence = OfflineFence()
    let task = Task { [weak self] in
      await previous?.value
      guard !Task.isCancelled else { return }
      await self?.runCapture(job, id: id, fence: fence, shelf: shelf)
    }
    captures[origin, default: [:]][job.artifactID] = Running(id: id, job: job, fence: fence, task: task)
    tail = task
  }

  private func finished(_ job: Job, id: UUID, origin: String) {
    guard captures[origin]?[job.artifactID]?.id == id else { return }
    captures[origin]?[job.artifactID] = nil
    resumeWaiting(origin) { $0.artifactID == job.artifactID }
  }

  private func mayRun(_ job: Job, origin: String, base: OfflineManifest?) -> Bool {
    guard allowsAutomatic(origin) else { return false }
    if let read = job.read { return needs(read, origin: origin) }
    return base?.kind == .automatic && mayRefresh
  }

  private func runCapture(_ job: Job, id: UUID, fence: OfflineFence, shelf: Shelf) async {
    guard current(shelf) else { return }
    let origin = shelf.account.origin
    let artifactID = job.artifactID
    shelf.scope.hold(artifactID)
    defer { shelf.scope.release(artifactID) }
    guard let latest = shelves[origin] else { return }
    let base = latest.manifests[artifactID].flatMap { shelf.scope.isEvicted($0.copyID) ? nil : $0 }
    guard job.isAutomatic ? mayRun(job, origin: origin, base: base) : !backedOff(latest) else {
      finished(job, id: id, origin: origin)
      if !job.isAutomatic {
        shelves[origin]?.activity[artifactID] = .refused(.busy)
      } else if let wanted = waiting(job) {
        saveRead(wanted, origin: origin)
      }
      return
    }
    guard !job.ofSpace || job.acceptsMetered || !isMetered else {
      finished(job, id: id, origin: origin)
      shelves[origin]?.activity[artifactID] = .refused(.metered)
      return
    }
    let ask = latest.ask
    let metered = job.isAutomatic && network.expensive
    captures[origin]?[artifactID]?.metered = metered
    let total = min(job.limit ?? total, metered ? OfflineLimits.metered : total)
    let fetcher: any OfflineFetching =
      job.isAutomatic
      ? OfflineBudget(fetcher(), limit: total, expensive: metered)
      : job.ofSpace
        ? OfflineBudget(
          fetcher(), limit: total, expensive: job.acceptsMetered, constrained: job.acceptsMetered, reports: true)
        : fetcher()
    defer { fetcher.finish() }
    let clock = OfflineServerClock()
    let promotes = !job.isAutomatic && base?.kind == .automatic && base?.suspended == false
    let capture = OfflineCapture(
      artifactID: artifactID, origin: origin, kind: job.kind, base: base, reuse: job.reuse || promotes,
      scope: shelf.scope, backend: backend(shelf.api), fetcher: fetcher, device: device,
      replay: metered ? { _ in .unfinished } : replay, total: total, read: job.read, nested: job.nested,
      asksForSpaces: job.asked && !job.ofSpace,
      savedBySpace: base.map { $0.spaces(addedBy: job.spaceID, asked: job.asked) } ?? job.spaceID.map { [$0] }, fence: fence, clock: clock,
      policy: shelf.scope.policy(artifactID))
    let outcome: Result<OfflineManifest, Error>
    do {
      outcome = .success(try await Task.detached { [capture] in try await capture.run() }.cancellable())
    } catch {
      outcome = .failure(error)
    }
    guard current(shelf) else { return }
    switch outcome {
    case .success(let manifest):
      await publish(manifest, job: job, shelf: shelf, ask: ask, isNew: base == nil, policy: capture.policy,
        time: clock.time)
      finished(job, id: id, origin: origin)
    case .failure(let error):
      if error is OfflineIsSpace {
        guard !Task.isCancelled else { return }
        finished(job, id: id, origin: origin)
        shelves[origin]?.activity[artifactID] = nil
        if shelves[origin]?.offered == nil { await heard(true, ask) }
        guard !Task.isCancelled, current(shelf) else { return }
        saveSpace(artifactID, origin: origin)
        return resumeWaiting()
      }
      let failure = OfflineFailure.of(error)
      let cancelled = Task.isCancelled
      heardTime(shelf, clock.time)
      if !cancelled { finished(job, id: id, origin: origin) }
      if failure == .refused(.turnedOff) { await heard(false, ask) }
      guard !cancelled, current(shelf) else { return }
      if failure == .refused(.lessComplete) {
        shelves[origin]?.outdated.insert(artifactID)
        if !metered { shelves[origin]?.restUntil[artifactID] = device.now().addingTimeInterval(Self.checkInterval) }
      }
      if job.isAutomatic {
        rest(job, after: failure, metered: metered, origin: origin)
      } else {
        let quiet = failure == .refused(.lessComplete) && !job.asked
        shelves[origin]?.activity[artifactID] = quiet ? nil : failure.refusal.map(OfflineActivity.refused)
      }
      handle(failure, artifactID: artifactID, shelf: shelf)
      if failure == .refused(.notOffered) { await heard(nil, ask) }
      resumeWaiting()
    }
  }

  private func waiting(_ job: Job) -> Waiting? {
    job.read.map { Waiting(read: $0, opened: job.opened ?? device.now()) }
  }

  private func rest(_ job: Job, after failure: OfflineFailure, metered: Bool, origin: String) {
    let wanted = waiting(job)
    switch failure {
    case .closed: break
    case .unavailable:
      let misses = (shelves[origin]?.misses ?? 0) + 1
      shelves[origin]?.misses = misses
      let pause = device.now().addingTimeInterval(Self.defaultBackoff)
      if misses >= Self.missesBeforeRest { shelves[origin]?.automaticRest = pause }
      guard let wanted else {
        shelves[origin]?.restUntil[job.artifactID] = pause
        return
      }
      let strikes = (shelves[origin]?.strikes[wanted.read] ?? 0) + 1
      shelves[origin]?.strikes[wanted.read] = strikes
      shelves[origin]?.readRest[wanted.read] =
        strikes == 1 ? device.now().addingTimeInterval(Self.firstBackoff) : pause
      wait(wanted, origin: origin)
    case .refused(.tooLarge) where metered && !network.expensive:
      if let wanted { wait(wanted, origin: origin) }
    case .rateLimited: if let wanted { wait(wanted, origin: origin) }
    default: rest(job, origin: origin)
    }
  }

  private func rest(_ job: Job, origin: String) {
    let until = device.now().addingTimeInterval(Self.checkInterval)
    if let read = job.read {
      shelves[origin]?.readRest[read] = until
    } else {
      shelves[origin]?.restUntil[job.artifactID] = until
    }
  }

  private func publish(
    _ manifest: OfflineManifest, job: Job, shelf: Shelf, ask: OfflineAsk, isNew: Bool, policy: Int, time: Date?
  ) async {
    let origin = shelf.account.origin
    let scope = shelf.scope
    let id = manifest.artifactID
    var generation: Int
    var files: OfflineShelfFiles?
    repeat {
      generation = scope.policy(id)
      files = await Task.detached { try? scope.load() }.value
      guard current(shelf), shelves[origin]?.turnedOff == ask.turnedOff else { return }
    } while generation != scope.policy(id)
    let cancelled = Task.isCancelled
    if !cancelled, !job.isAutomatic { shelves[origin]?.activity[id] = nil }
    guard files?.manifests.contains(where: { $0.copyID == manifest.copyID }) == true else { return }
    if cancelled, isNew {
      scope.advancePolicy(id)
      scope.remove(artifactID: id)
      return
    }
    adopt(manifest, origin: origin)
    shelves[origin]?.commentBytes[manifest.copyID] = files?.comments[manifest.copyID]
    if shelves[origin]?.offered == nil { await heard(true, ask) }
    if job.isAutomatic {
      shelves[origin]?.misses = 0
      if let read = job.read { shelves[origin]?.strikes[read] = nil }
      if let asked = job.opened {
        scope.change(saving: true) { if $0.opened[id] == nil { $0.open(id, at: asked) } }
        revision += 1
      }
      if let read = job.read, manifest.document(pageID: read.pageID)?.gaps.isEmpty == false { rest(job, origin: origin) }
    }
    heardTime(shelf, time)
    if generation != policy { await suspend(id, origin: origin) } else { refreshComments(id, origin: origin) }
    await trim(shelf)
  }

  private func trim(_ shelf: Shelf) async {
    let scope = shelf.scope
    let limits = limits
    let now = device.now()
    let time = shelf.clock.time
    let evicted = await Task.detached { scope.evict(limits, now: now, serverTime: time) }.value
    guard current(shelf) else { return }
    let origin = shelf.account.origin
    for manifest in evicted where shelves[origin]?.manifests[manifest.artifactID]?.copyID == manifest.copyID {
      drop(manifest.artifactID, origin: origin)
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
    if let old = shelves[origin]?.manifests[manifest.artifactID]?.copyID {
      shelves[origin]?.marks[old] = nil
      shelves[origin]?.commentBytes[old] = nil
    }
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
      if manifest.kind == .manual, OfflineAccess.of(manifest, seen: shelf.marks[manifest.copyID], now: now) == .overdue {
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
    let run = Task { await verifyAll() }
    sweeping = run
    await run.value
    sweeping = nil
  }

  private struct Due {
    let artifactID: String
    let shelf: Shelf
    let since: Date
  }

  private func verifyAll() async {
    var due: [Due] = []
    for origin in shelves.keys.sorted() {
      await ready(origin)
      tick(origin)
      guard let shelf = shelves[origin] else { continue }
      if shelf.loaded { await trim(shelf) }
      due += listDue(origin)
    }
    due.sort { $0.since < $1.since }
    var blocked: Set<String> = []
    var checks = 0
    for item in due where checks < Self.checksPerPass && !blocked.contains(item.shelf.account.origin) {
      let origin = item.shelf.account.origin
      guard current(item.shelf) else { continue }
      checks += 1
      let now = device.now()
      item.shelf.scope.change(saving: true) { $0.tried[item.artifactID] = now }
      switch await verify(item.artifactID, origin: origin) {
      case .unavailable, .rateLimited, .unauthorized, .closed: blocked.insert(origin)
      default: continue
      }
    }
    for shelf in shelves.values where shelf.loaded { await trim(shelf) }
  }

  private func listDue(_ origin: String) -> [Due] {
    guard let shelf = shelves[origin], !backedOff(shelf) else { return [] }
    let now = device.now()
    let tried = shelf.scope.dates?.tried ?? [:]
    return copies(origin: origin).compactMap { copy in
      let id = copy.manifest.artifactID
      let age = now.timeIntervalSince(copy.manifest.checkedAt)
      let refreshes = mayRefresh && (copy.manifest.kind == .manual || allowsAutomatic(origin))
      let refresh = copy.outdated && refreshes && !rests(id, origin: origin)
      guard copy.access != .open || age >= Self.checkInterval || age < 0 || refresh else { return nil }
      if let until = shelf.unreadableUntil[id], now < until { return nil }
      return Due(artifactID: id, shelf: shelf, since: min(now, max(copy.manifest.checkedAt, tried[id] ?? .distantPast)))
    }
  }

  @discardableResult
  func verify(_ artifactID: String, origin: String) async -> OfflineCheck {
    guard let shelf = shelves[origin], let before = shelf.manifests[artifactID] else { return .none }
    if backedOff(shelf) { return .rateLimited }
    if let until = shelf.unreadableUntil[artifactID], device.now() < until { return .unreadable }
    let ask = shelf.ask
    let generation = shelf.scope.policy(artifactID)
    let clock = OfflineServerClock()
    let outcome: Result<OfflineCapture.Policy, Error>
    var space: OfflineSpace?
    do {
      let found = try await OfflineCapture.policy(artifactID, backend: backend(shelf.api), clock: clock)
      if before.index != nil { space = try await backend(shelf.api).offlineSpace(id: artifactID) }
      outcome = .success(found)
    } catch {
      outcome = .failure(error)
    }
    guard current(shelf) else { return .closed }
    switch outcome {
    case .success(let found):
      heardTime(shelf, clock.time)
      await heard(found.offered ? true : nil, ask)
    case .failure(let error) where OfflineFailure.of(error) == .refused(.turnedOff):
      await heard(false, ask)
      return .turnedOff
    default: break
    }
    guard let saved = shelves[origin]?.manifests[artifactID] else { return .none }
    guard saved.copyID == before.copyID else { return .current }
    let stricter = switch outcome {
    case .success(let found): saved.refusal(found.facts, now: device.now()) != nil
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
    if saved.refusal(policy.facts, now: device.now()) != nil {
      forget(artifactID, shelf: shelf)
      return .removed
    }
    let head = policy.facts.headVersion ?? 0
    let home = saved.document(pageID: nil)?.version
    guard saved.facts.sameSharing(as: policy.facts), home.map({ head >= $0 }) ?? true else {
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
    guard !kept.isEmpty || saved.index != nil else {
      forget(artifactID, shelf: shelf)
      return .removed
    }
    var checked = OfflineManifest(
      copyID: saved.copyID, kind: saved.kind, facts: policy.facts, readerOrigin: saved.readerOrigin,
      savedAt: saved.savedAt, checkedAt: saved.checkedAt, documents: kept, gaps: saved.gaps, suspended: saved.suspended, homeID: saved.homeID,
      aliases: saved.aliases.filter { alias in
        alias.value == OfflineManifest.home || kept.contains { $0.pageID == alias.value }
      }, savedBySpace: saved.savedBySpace)
    if kept.count == saved.documents.count, saved.facts == policy.facts { checked = saved }
    let listed = space?.homeIsIndex == true
    checked.index = saved.index == nil ? nil : listed ? space?.index : saved.index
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
    refreshComments(artifactID, origin: origin, onlyDue: true)
    let savedPages = Dictionary(
      kept.compactMap { document in document.pageID.map { ($0, document.version) } }, uniquingKeysWith: { first, _ in first })
    let stale = (saved.index != nil && !listed) || home.map { $0 != head } ?? false || (saved.kind == .manual ? savedPages != pages : savedPages.contains { pages[$0] != $1 })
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
    if kind == .automatic,
      shelf.scope.dates?.isExpired(artifactID, serverTime: shelf.clock.time, keep: limits.keep) == true
    { return }
    guard mayRefresh, kind == .manual || allowsAutomatic(origin), !backedOff(shelf), locked || !rests(artifactID, origin: origin) else {
      shelves[origin]?.outdated.insert(artifactID)
      return
    }
    startCapture(Job(artifactID: artifactID, kind: kind, reuse: reuse), shelf: shelf)
  }

  private func rests(_ artifactID: String, origin: String) -> Bool {
    shelves[origin]?.restUntil[artifactID].map { device.now() < $0 } ?? false
  }

  func refreshComments(_ artifactID: String, origin: String, onlyDue: Bool = false) {
    guard let shelf = shelves[origin], mayReadComments(artifactID, shelf: shelf) else { return }
    if onlyDue, let last = shelf.commentsReadAt[artifactID],
      (0..<Self.checkInterval).contains(device.now().timeIntervalSince(last))
    { return }
    let key = "\(shelf.opening)/\(artifactID)"
    guard commentsQueued.insert(key).inserted else { return }
    let previous = commentsTail
    commentsTail = Task { [weak self] in
      await previous?.value
      self?.commentsQueued.remove(key)
      await self?.readComments(artifactID, opening: shelf)
    }
  }

  private func mayReadComments(_ artifactID: String, shelf: Shelf) -> Bool {
    guard current(shelf), shelf.loaded, shelf.offered == true, let manifest = shelf.manifests[artifactID],
      !manifest.suspended, foreground, network.reachable, !network.constrained, !backedOff(shelf)
    else { return false }
    return manifest.kind == .manual || (!network.expensive && !lowPower())
  }

  private func stopComments() {
    guard let reading = commentsRead, let shelf = shelves[reading.origin],
      mayReadComments(reading.artifactID, shelf: shelf)
    else {
      commentsRead?.task.cancel()
      return
    }
  }

  private func readComments(_ artifactID: String, opening: Shelf) async {
    let origin = opening.account.origin
    guard current(opening), let shelf = shelves[origin], mayReadComments(artifactID, shelf: shelf),
      let manifest = shelf.manifests[artifactID]
    else { return }
    let scope = shelf.scope
    let policy = scope.policy(artifactID)
    let backend = backend(shelf.api)
    let now = device.now()
    let fence = OfflineFence()
    let key = "\(shelf.opening)/\(artifactID)"
    commentsFences[key] = fence
    defer { if commentsFences[key] === fence { commentsFences[key] = nil } }
    let outcome: Result<CommentListing, Error>
    do {
      let expensive = manifest.kind == .manual
      let task = Task.detached { try await backend.offlineComments(id: artifactID, expensive: expensive) }
      commentsRead = CommentsRead(origin: origin, artifactID: artifactID, task: task)
      defer { commentsRead = nil }
      outcome = .success(try await task.value)
    } catch {
      outcome = .failure(error)
    }
    guard current(opening) else { return }
    switch outcome {
    case .success(let listing):
      let hasSpace = (device.freeBytes() ?? 0) >= OfflineLimits.freeSpace
      let (narrowed, written) = await Task.detached { () -> (Bool, Int?) in
        let narrowed = listing.seesEveryone ? false : (try? scope.removeWiderComments(artifactID)) ?? false
        guard hasSpace, let comments = try? OfflineComments.of(listing, manifest: manifest, at: now) else { return (narrowed, nil) }
        return (narrowed, try? scope.saveComments(comments, of: manifest, policy: policy, fence: fence))
      }.value
      guard current(opening) else { return }
      if narrowed {
        commentsRevision += 1
        forgetCommentBytes(artifactID, origin: origin)
      }
      guard let written, commentsFences[key] === fence else { return }
      shelves[origin]?.commentsDenied.remove(artifactID)
      if listing.seesEveryone { shelves[origin]?.commentsOwnOnly.remove(artifactID) }
      shelves[origin]?.commentsReadAt[artifactID] = now
      shelves[origin]?.commentBytes[manifest.copyID] = written
      commentsRevision += 1
      if manifest.kind == .automatic { await trim(shelf) }
    case .failure(let error):
      let failure = OfflineFailure.of(error)
      switch failure {
      case .denied:
        await dropComments(artifactID, origin: origin, ask: shelf.ask)
      case .unauthorized, .rateLimited: handle(failure, artifactID: artifactID, shelf: shelf)
      case .refused(.tooLarge):
        let written = await Task.detached { () -> Int? in
          try? scope.removeComments(artifactID)
          let notice = OfflineComments(readAt: now, seesEveryone: false, mayComment: true, pages: [], tooLarge: true)
          return try? scope.saveComments(notice, of: manifest, policy: policy, fence: fence)
        }.value
        guard current(opening) else { return }
        forgetCommentBytes(artifactID, origin: origin)
        commentsRevision += 1
        guard let written, current(opening), commentsFences[key] === fence else { return }
        shelves[origin]?.commentsReadAt[artifactID] = now
        shelves[origin]?.commentBytes[manifest.copyID] = written
      default: break
      }
    }
  }

  private func forgetCommentBytes(_ artifactID: String, origin: String) {
    if let copyID = shelves[origin]?.manifests[artifactID]?.copyID { shelves[origin]?.commentBytes[copyID] = nil }
  }

  func narrowComments(_ artifactID: String, origin: String, ask: OfflineAsk?) async {
    guard let shelf = shelves[origin], let ask, ask.opening == shelf.opening, shelf.manifests[artifactID] != nil else {
      return
    }
    let scope = shelf.scope
    shelves[origin]?.commentsOwnOnly.insert(artifactID)
    commentsFences.removeValue(forKey: "\(shelf.opening)/\(artifactID)")?.close()
    commentsRevision += 1
    let removed = await Task.detached { (try? scope.removeWiderComments(artifactID)) == true }.value
    if removed, current(shelf) { forgetCommentBytes(artifactID, origin: origin) }
  }

  func dropComments(_ artifactID: String, origin: String, ask: OfflineAsk?) async {
    guard let shelf = shelves[origin], let ask, ask.opening == shelf.opening else { return }
    let scope = shelf.scope
    shelves[origin]?.commentsDenied.insert(artifactID)
    forgetCommentBytes(artifactID, origin: origin)
    commentsFences.removeValue(forKey: "\(shelf.opening)/\(artifactID)")?.close()
    commentsRevision += 1
    await Task.detached { try? scope.removeComments(artifactID) }.value
  }

  func comments(_ artifactID: String, pageID: String?, origin: String) async -> OfflineCommentPage? {
    tick(origin)
    guard let shelf = shelves[origin], let copy = copy(artifactID, origin: origin), copy.access == .open,
      copy.manifest.document(pageID: pageID) != nil, !shelf.commentsDenied.contains(artifactID)
    else { return nil }
    let scope = shelf.scope
    let copyID = copy.manifest.copyID
    let found = await Task.detached { scope.comments(copyID)?.page(pageID) }.value
    guard current(shelf), self.copy(artifactID, origin: origin)?.access == .open,
      shelves[origin]?.commentsDenied.contains(artifactID) == false,
      found?.listing.seesEveryone != true || found?.tooLarge == true || shelves[origin]?.commentsOwnOnly.contains(artifactID) == false
    else { return nil }
    return found
  }

  func waitForComments() async {
    while let task = commentsTail {
      await task.value
      if task == commentsTail { return }
    }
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

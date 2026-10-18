import Foundation

@MainActor
public final class InboxModel: ObservableObject {
  public static let pageSize = 50

  @Published public private(set) var counts: NotificationCounts?
  @Published public private(set) var availability: CLIFeatureAvailability = .unknown
  @Published public var section: InboxSection = .needsYou {
    didSet {
      guard oldValue != section, let selectedID,
        !rows(section).contains(where: { $0.id == selectedID })
      else { return }
      self.selectedID = nil
    }
  }
  @Published public private(set) var items: [InboxSection: [NotificationItem]] = [:]
  @Published public private(set) var nextCursor: [InboxSection: String] = [:]
  @Published public private(set) var loadedSections: Set<InboxSection> = []
  @Published public private(set) var loadingSections: Set<InboxSection> = []
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var isDisabledOnServer = false
  @Published public var selectedID: String?

  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?

  private let cli: any AgnesCLIProviding
  private let probe: CLIFeatureProbe
  private let clock: () -> Date
  private var workspaceEpoch = 0
  private var countsInFlight: Task<Void, Never>?
  private var consecutiveFailures = 0
  private var retryAfter: Date?
  private var sectionSequence: [InboxSection: Int] = [:]

  public init(
    cli: any AgnesCLIProviding = AgnesCLIClient(), probe: CLIFeatureProbe = .shared,
    clock: @escaping () -> Date = Date.init
  ) {
    self.cli = cli
    self.probe = probe
    self.clock = clock
  }

  public func rows(_ section: InboxSection) -> [NotificationItem] { items[section] ?? [] }

  public func groups(_ section: InboxSection) -> [InboxGroup] { InboxKind.groups(rows(section)) }

  public var selectedItem: NotificationItem? {
    guard let selectedID else { return nil }
    return rows(section).first { $0.id == selectedID }
  }

  public func count(for section: InboxSection) -> Int? {
    guard let counts else { return nil }
    switch section {
    case .needsYou: return counts.needsYou
    case .updates: return counts.updatesUnread
    }
  }

  public func refreshCounts(executable: URL, respectingBackoff: Bool) async {
    if respectingBackoff, let retryAfter, clock() < retryAfter { return }
    if let countsInFlight {
      await countsInFlight.value
      return
    }
    let task = Task { @MainActor in
      await self.performCountsRefresh(executable: executable)
    }
    countsInFlight = task
    await task.value
    countsInFlight = nil
  }

  private func ensureAvailable(executable: URL) async -> Bool {
    let epoch = workspaceEpoch
    let result = await probe.availability(.inbox, executable: executable, cli: cli)
    guard epoch == workspaceEpoch else { return false }
    availability = result
    return result == .available
  }

  private func performCountsRefresh(executable: URL) async {
    guard await ensureAvailable(executable: executable) else { return }
    let epoch = workspaceEpoch
    do {
      let fresh = try await cli.notificationCounts(executable: executable)
      guard epoch == workspaceEpoch else { return }
      counts = fresh
      isDisabledOnServer = false
      consecutiveFailures = 0
      retryAfter = nil
    } catch is CancellationError {
      return
    } catch {
      guard epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  public func load(_ section: InboxSection, executable: URL) async {
    guard await ensureAvailable(executable: executable) else { return }
    let epoch = workspaceEpoch
    let sequence = (sectionSequence[section] ?? 0) + 1
    sectionSequence[section] = sequence
    loadingSections.insert(section)
    defer {
      if sectionSequence[section] == sequence { loadingSections.remove(section) }
    }
    do {
      let page = try await cli.notifications(
        executable: executable, section: section, before: nil, limit: Self.pageSize)
      guard epoch == workspaceEpoch, sectionSequence[section] == sequence else { return }
      items[section] = page.items
      nextCursor[section] = page.nextCursor
      loadedSections.insert(section)
      errorMessage = nil
      isDisabledOnServer = false
    } catch is CancellationError {
      return
    } catch {
      guard epoch == workspaceEpoch, sectionSequence[section] == sequence else { return }
      apply(error)
    }
  }

  public func loadMore(_ section: InboxSection, executable: URL) async {
    guard let cursor = nextCursor[section], !loadingSections.contains(section) else { return }
    let epoch = workspaceEpoch
    let sequence = sectionSequence[section] ?? 0
    loadingSections.insert(section)
    defer {
      if sectionSequence[section] == sequence { loadingSections.remove(section) }
    }
    do {
      let page = try await cli.notifications(
        executable: executable, section: section, before: cursor, limit: Self.pageSize)
      guard epoch == workspaceEpoch, sectionSequence[section] == sequence else { return }
      let known = Set(rows(section).map(\.id))
      items[section] = rows(section) + page.items.filter { !known.contains($0.id) }
      nextCursor[section] = page.nextCursor
    } catch is CancellationError {
      return
    } catch {
      guard epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  public func markSeen(executable: URL) async {
    guard await ensureAvailable(executable: executable) else { return }
    do {
      try await cli.markNotificationsSeen(executable: executable)
      await refreshCounts(executable: executable, respectingBackoff: false)
    } catch {
      return
    }
  }

  public func open(_ item: NotificationItem, executable: URL) async {
    selectedID = item.id
    guard item.isUnread else { return }
    let epoch = workspaceEpoch
    do {
      try await cli.markNotificationRead(executable: executable, id: item.id)
      guard epoch == workspaceEpoch else { return }
      let now = ISO8601DateFormatter().string(from: clock())
      replace(item.id) { $0.readAt = $0.readAt ?? now }
      await refreshCounts(executable: executable, respectingBackoff: false)
    } catch {
      guard epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  public func markUnread(_ item: NotificationItem, executable: URL) async {
    let epoch = workspaceEpoch
    do {
      try await cli.markNotificationUnread(executable: executable, id: item.id)
      guard epoch == workspaceEpoch else { return }
      replace(item.id) { $0.readAt = nil }
      await refreshCounts(executable: executable, respectingBackoff: false)
    } catch {
      guard epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  public func markAllRead(_ section: InboxSection, executable: URL) async {
    let epoch = workspaceEpoch
    do {
      try await cli.markAllNotificationsRead(executable: executable, section: section)
      guard epoch == workspaceEpoch else { return }
      await load(section, executable: executable)
      await refreshCounts(executable: executable, respectingBackoff: false)
    } catch {
      guard epoch == workspaceEpoch else { return }
      apply(error)
    }
  }

  private func replace(_ id: String, _ body: (inout NotificationItem) -> Void) {
    for section in InboxSection.allCases {
      guard var list = items[section], let index = list.firstIndex(where: { $0.id == id }) else {
        continue
      }
      body(&list[index])
      items[section] = list
    }
  }

  private func apply(_ error: Error) {
    if let cliError = error as? AgnesCLIError {
      if cliError.isAuthenticationFailure {
        onAuthenticationFailure?(error)
        return
      }
      if cliError.isCommandUnavailable {
        availability = .needsUpdate
        return
      }
    }
    if case AgnesCLIError.commandFailed(_, let stderr) = error, stderr.contains("Postgres") {
      isDisabledOnServer = true
      return
    }
    consecutiveFailures += 1
    retryAfter = clock().addingTimeInterval(RefreshBackoff.delay(afterFailures: consecutiveFailures))
    errorMessage = error.localizedDescription
  }

  public func cancelLoads() {
    countsInFlight?.cancel()
    countsInFlight = nil
  }

  public func invalidate() {
    cancelLoads()
    workspaceEpoch += 1
    counts = nil
    availability = .unknown
    items = [:]
    nextCursor = [:]
    loadedSections = []
    loadingSections = []
    errorMessage = nil
    isDisabledOnServer = false
    selectedID = nil
    consecutiveFailures = 0
    retryAfter = nil
    sectionSequence = [:]
  }
}

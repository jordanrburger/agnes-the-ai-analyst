import Foundation

@MainActor
public final class ChannelsModel: ObservableObject {
  @Published public private(set) var rows: [ChannelRailRow] = []
  @Published public private(set) var availability: CLIFeatureAvailability = .unknown
  @Published public private(set) var isDisabledOnServer = false
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var hasLoaded = false

  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?

  private let cli: any AgnesCLIProviding
  private let probe: CLIFeatureProbe
  private let clock: () -> Date
  private struct LoadKey: Equatable {
    let epoch: Int
    let executable: URL
  }

  private let loads: OwnedLoad<LoadKey>
  private var workspaceEpoch = 0
  private var consecutiveFailures = 0
  private var retryAfter: Date?
  private var capability: CapabilityState = .unknown

  static let disabledCodes: Set<String> = ["chat_channels_disabled", "requires_postgres_backend"]

  public init(
    cli: any AgnesCLIProviding = AgnesCLIClient(), probe: CLIFeatureProbe = .shared,
    clock: @escaping () -> Date = Date.init
  ) {
    self.cli = cli
    self.probe = probe
    self.clock = clock
    loads = OwnedLoad(clock: clock)
  }

  var railPhase: RailSectionPhase {
    .resolve(
      hasRows: !rows.isEmpty, hasLoaded: hasLoaded, failed: errorMessage != nil,
      unavailable: capability == .off || isDisabledOnServer || availability == .needsUpdate)
  }

  public var isVisible: Bool { railPhase != .hidden }

  public func row(id: String) -> ChannelRailRow? {
    rows.first { $0.id == id }
  }

  public func refresh(
    executable: URL, respectingBackoff: Bool, capability: CapabilityState? = nil
  ) async {
    if let capability { self.capability = capability }
    guard self.capability != .off else {
      rows = []
      return
    }
    if respectingBackoff, let retryAfter, clock() < retryAfter { return }
    await loads.run(loadKey(executable), mode: respectingBackoff ? .share : .replace) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  private func loadKey(_ executable: URL) -> LoadKey {
    LoadKey(epoch: workspaceEpoch, executable: executable)
  }

  private func performRefresh(
    executable: URL, isCurrent: @escaping @MainActor () -> Bool
  ) async -> Bool {
    let epoch = workspaceEpoch
    let availability = await probe.availability(.channels, executable: executable, cli: cli)
    guard epoch == workspaceEpoch, isCurrent() else { return false }
    self.availability = availability
    guard availability == .available else { return availability == .needsUpdate }
    do {
      let fresh = try await cli.channelRail(executable: executable)
      guard epoch == workspaceEpoch, isCurrent() else { return false }
      rows = fresh
      errorMessage = nil
      isDisabledOnServer = false
      hasLoaded = true
      consecutiveFailures = 0
      retryAfter = nil
      return true
    } catch is CancellationError {
      return false
    } catch {
      guard epoch == workspaceEpoch, isCurrent() else { return false }
      apply(error)
      return false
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
      if case .typed(let code, _) = cliError,
        Self.disabledCodes.contains(code) || capability == .unknown
      {
        isDisabledOnServer = true
        rows = []
        consecutiveFailures = 0
        retryAfter = nil
        return
      }
    }
    consecutiveFailures += 1
    retryAfter = clock().addingTimeInterval(RefreshBackoff.delay(afterFailures: consecutiveFailures))
    errorMessage = error.localizedDescription
  }

  public func markRead(channelID: String, threadUnreadDelta: Int, executable: URL?) async {
    if let index = rows.firstIndex(where: { $0.id == channelID }) {
      rows[index].unread = max(rows[index].unread - threadUnreadDelta, 0)
      rows[index].mentioned = false
    }
    guard let executable else { return }
    await refresh(executable: executable, respectingBackoff: false)
  }

  public func cancelLoads() {
    loads.cancel()
  }

  public func invalidate() {
    cancelLoads()
    workspaceEpoch += 1
    rows = []
    availability = .unknown
    isDisabledOnServer = false
    errorMessage = nil
    hasLoaded = false
    consecutiveFailures = 0
    retryAfter = nil
    capability = .unknown
  }
}

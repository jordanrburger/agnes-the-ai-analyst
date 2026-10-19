import AgnesCore
import Foundation

public enum RefreshBackoff {
  public static let base: TimeInterval = 60
  public static let ceiling: TimeInterval = 15 * 60

  public static func delay(afterFailures failures: Int) -> TimeInterval {
    guard failures > 0 else { return 0 }
    let exponent = min(failures - 1, 10)
    return min(ceiling, base * pow(2, Double(exponent)))
  }
}

@MainActor
public final class AgentConversationsModel: ObservableObject {
  @Published public private(set) var rows: [AgentConversationRow] = []
  @Published public private(set) var availability: CLIFeatureAvailability = .unknown
  @Published public private(set) var isDisabledOnServer = false
  @Published public private(set) var errorMessage: String?
  @Published public private(set) var hasLoaded = false
  @Published public var expandedAgentIDs: Set<String> = []
  @Published public private(set) var mutationError: String?

  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?
  public var onRowsChanged: (@MainActor () -> Void)?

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

  static let disabledCodes: Set<String> = ["agent_conversations_disabled", "requires_postgres_backend"]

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

  public func row(forSession sessionID: String) -> AgentConversationRow? {
    rows.first { $0.sessionID == sessionID || $0.topics.contains { $0.sessionID == sessionID } }
  }

  public func target(forSession sessionID: String) -> AgentThreadTarget? {
    for row in rows {
      if row.sessionID == sessionID { return .main(agentSlug: row.agentSlug) }
      if row.topics.contains(where: { $0.sessionID == sessionID }) { return .topic(topicID: sessionID) }
    }
    return nil
  }

  public func agentPostSeq(forSession sessionID: String) -> Int? {
    for row in rows {
      if row.sessionID == sessionID { return row.agentPostSeq }
      if let topic = row.topics.first(where: { $0.sessionID == sessionID }) { return topic.agentPostSeq }
    }
    return nil
  }

  func readSeq(forSession sessionID: String) -> Int? {
    for row in rows {
      if row.sessionID == sessionID { return row.readSeq }
      if let topic = row.topics.first(where: { $0.sessionID == sessionID }) { return topic.readSeq }
    }
    return nil
  }

  public func title(forSession sessionID: String) -> String? {
    for row in rows {
      if row.sessionID == sessionID { return row.displayName }
      if let topic = row.topics.first(where: { $0.sessionID == sessionID }) {
        return topic.displayTitle
      }
    }
    return nil
  }

  public func refresh(
    executable: URL, respectingBackoff: Bool, capability: CapabilityState? = nil
  ) async {
    if let capability { self.capability = capability }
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
    let availability = await probe.availability(.agentConversations, executable: executable, cli: cli)
    guard epoch == workspaceEpoch, isCurrent() else { return false }
    self.availability = availability
    guard availability == .available else { return availability == .needsUpdate }
    do {
      let fresh = try await cli.agentConversations(executable: executable)
      guard epoch == workspaceEpoch, isCurrent() else { return false }
      rows = fresh
      errorMessage = nil
      isDisabledOnServer = false
      hasLoaded = true
      consecutiveFailures = 0
      retryAfter = nil
      onRowsChanged?()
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
      if case .typed(let code, _) = cliError,
        Self.disabledCodes.contains(code) || capability == .unknown
      {
        isDisabledOnServer = true
        rows = []
        consecutiveFailures = 0
        retryAfter = nil
        return
      }
      if cliError.isCommandUnavailable {
        availability = .needsUpdate
        return
      }
    }
    consecutiveFailures += 1
    retryAfter = clock().addingTimeInterval(RefreshBackoff.delay(afterFailures: consecutiveFailures))
    errorMessage = error.localizedDescription
  }

  public func acknowledge(sessionID: String, seq: Int, executable: URL) async -> Bool {
    guard availability == .available, let target = target(forSession: sessionID) else { return false }
    if let readSeq = readSeq(forSession: sessionID), readSeq >= seq { return true }
    let epoch = workspaceEpoch
    do {
      try await cli.markThreadRead(executable: executable, target: target, seq: seq)
      guard epoch == workspaceEpoch else { return false }
      rows = rows.map { $0.markingRead(sessionID: sessionID, upTo: seq) }
      await refresh(executable: executable, respectingBackoff: false)
      return true
    } catch {
      return false
    }
  }

  public func createTopic(agentSlug: String, title: String, executable: URL) async -> AgentThreadRow? {
    let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return nil }
    return await mutate(executable: executable) {
      try await self.cli.createTopic(executable: executable, agentSlug: agentSlug, title: trimmed)
    }
  }

  public func renameTopic(topicID: String, title: String, executable: URL) async {
    let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return }
    _ = await mutate(executable: executable) {
      try await self.cli.renameTopic(executable: executable, topicID: topicID, title: trimmed)
    }
  }

  public func setTopicClosed(topicID: String, closed: Bool, executable: URL) async -> Bool {
    let result: Bool? = await mutate(executable: executable) {
      try await self.cli.setTopicClosed(executable: executable, topicID: topicID, closed: closed)
      return true
    }
    return result ?? false
  }

  public func clearMutationError() {
    mutationError = nil
  }

  private func mutate<T: Sendable>(
    executable: URL, _ body: @escaping @MainActor () async throws -> T
  ) async -> T? {
    let epoch = workspaceEpoch
    do {
      let value = try await body()
      guard epoch == workspaceEpoch else { return nil }
      mutationError = nil
      await refresh(executable: executable, respectingBackoff: false)
      return value
    } catch is CancellationError {
      return nil
    } catch {
      guard epoch == workspaceEpoch else { return nil }
      if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
        onAuthenticationFailure?(error)
      }
      mutationError = error.localizedDescription
      return nil
    }
  }

  public func threads(agentSlug: String, closed: Bool, cursor: String?, executable: URL) async throws
    -> AgentThreadPage
  {
    try await cli.agentThreads(
      executable: executable, agentSlug: agentSlug, closed: closed, cursor: cursor)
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
    mutationError = nil
    hasLoaded = false
    expandedAgentIDs = []
    consecutiveFailures = 0
    retryAfter = nil
  }
}

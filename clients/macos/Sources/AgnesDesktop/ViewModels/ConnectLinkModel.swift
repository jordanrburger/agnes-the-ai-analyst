import AgnesCore
import Foundation

public struct SwitchDetails: Equatable, Sendable {
  public let origin: InstanceOrigin
  public let profile: String
  public let currentServer: String
  public let account: String
}

public enum ConnectProposal: Equatable, Sendable {
  case invalidLink
  case cliUnavailable
  case cliTooOld
  case connect(InstanceOrigin)
  case signIn(InstanceOrigin)
  case switchServer(SwitchDetails)
  case addServer(InstanceOrigin, profile: String)
  case signInServer(InstanceOrigin, profile: String)
  case switchToServer(InstanceOrigin, profile: String)

  public var origin: InstanceOrigin? {
    switch self {
    case .connect(let origin), .signIn(let origin): origin
    case .addServer(let origin, _), .signInServer(let origin, _), .switchToServer(let origin, _): origin
    case .switchServer(let details): details.origin
    case .invalidLink, .cliUnavailable, .cliTooOld: nil
    }
  }

  public var replacesServer: Bool {
    if case .switchServer = self { return true }
    return false
  }
}

@MainActor
public final class ConnectLinkModel: ObservableObject {
  @Published public private(set) var proposal: ConnectProposal?
  @Published public private(set) var proposalChanged = false
  @Published public private(set) var isWaiting = false
  @Published public private(set) var failure: String?

  private let account: AccountModel
  private var profile: String?
  private var signInTask: Task<Void, Never>?
  private var generation = 0
  private var pendingLink: (url: URL, executable: URL?)?
  private var pendingTask: Task<Void, Never>?

  public init(account: AccountModel) {
    self.account = account
  }

  nonisolated static func decide(
    origin: InstanceOrigin, status: AuthStatus, accountLabel: String,
    profiles: [CLIProfileRow] = [], activeProfile: String? = nil
  ) -> ConnectProposal? {
    if case .unreported = status.server { return .cliTooOld }
    if let active = profiles.first(where: { $0.name == activeProfile }) {
      if active.origin == origin { return status.signedIn ? nil : .signIn(origin) }
      if active.server == nil, !active.signedIn { return .connect(origin) }
      if let known = profiles.first(where: { $0.origin == origin }) {
        return known.signedIn
          ? .switchToServer(origin, profile: known.name) : .signInServer(origin, profile: known.name)
      }
      return .addServer(
        origin,
        profile: AccountModel.signInProfile(for: origin, profiles: profiles, active: activeProfile))
    }
    switch status.server {
    case .unreported:
      return .cliTooOld
    case .notConfigured:
      return .connect(origin)
    case .configured(let configured):
      if case .success(let current) = InstanceOrigin.parse(configured), current == origin {
        return status.signedIn ? nil : .signIn(origin)
      }
      return .switchServer(
        SwitchDetails(
          origin: origin, profile: status.profile ?? "default", currentServer: configured,
          account: accountLabel))
    }
  }

  public func receive(_ url: URL, executable: URL?) async {
    guard !isWaiting else { return }
    generation += 1
    if account.isBusy {
      pendingLink = (url, executable)
      waitForIdleAccount()
      return
    }
    pendingLink = nil
    await process(url, executable: executable)
  }

  private func waitForIdleAccount() {
    guard pendingTask == nil else { return }
    pendingTask = Task { [weak self] in
      guard let self else { return }
      for await busy in self.account.$isBusy.values where !busy { break }
      self.pendingTask = nil
      guard !Task.isCancelled, let link = self.pendingLink else { return }
      self.pendingLink = nil
      guard !self.isWaiting else { return }
      await self.process(link.url, executable: link.executable)
    }
  }

  private func process(_ url: URL, executable: URL?) async {
    let token = generation
    failure = nil
    proposalChanged = false
    guard case .success(let origin) = ConnectLink.parse(url) else {
      proposal = .invalidLink
      return
    }
    guard let executable else {
      proposal = .cliUnavailable
      return
    }
    let result = await evaluate(origin, executable: executable)
    guard token == generation else { return }
    proposal = result
  }

  private func waitUntilAccountIdle() async {
    guard account.isBusy else { return }
    for await busy in account.$isBusy.values where !busy { return }
  }

  public func confirm(executable: URL?) {
    guard let executable, let current = proposal, let origin = current.origin, !isWaiting else {
      return
    }
    isWaiting = true
    failure = nil
    proposalChanged = false
    signInTask = Task { [weak self] in
      guard let self else { return }
      defer {
        self.isWaiting = false
        self.signInTask = nil
      }
      var ran = false
      while !ran {
        await self.waitUntilAccountIdle()
        guard !Task.isCancelled else { return }
        let fresh = await self.evaluate(origin, executable: executable)
        guard !Task.isCancelled else { return }
        guard fresh == current else {
          self.proposal = fresh
          self.proposalChanged = fresh != nil
          return
        }
        guard !self.account.isBusy else { continue }
        switch current {
        case .addServer(_, let profile), .signInServer(_, let profile):
          ran = await self.account.signInServer(origin, executable: executable, profile: profile)
        case .switchToServer(_, let profile):
          ran = await self.account.switchProfile(to: profile, executable: executable)
        case .connect, .signIn, .switchServer, .invalidLink, .cliUnavailable, .cliTooOld:
          let target = SignInTarget(
            server: origin, profile: self.profile, replace: current.replacesServer)
          ran = await self.account.signIn(executable: executable, target: target)
        }
      }
      guard !Task.isCancelled else { return }
      if let message = self.account.signInFailure {
        self.failure = message
      } else {
        self.proposal = nil
      }
    }
  }

  public func cancel() {
    generation += 1
    pendingLink = nil
    pendingTask?.cancel()
    pendingTask = nil
    signInTask?.cancel()
    proposal = nil
    proposalChanged = false
    failure = nil
  }

  private func evaluate(_ origin: InstanceOrigin, executable: URL) async -> ConnectProposal? {
    await account.refreshProfileList(executable: executable)
    guard let status = await account.loadAuthStatus(executable: executable) else {
      return .cliTooOld
    }
    profile = status.profile
    let identity = account.identity
    let label = [identity?.name, identity?.email, status.accountId]
      .compactMap { $0 }.first { !$0.isEmpty } ?? ""
    return Self.decide(
      origin: origin, status: status, accountLabel: label, profiles: account.profiles,
      activeProfile: account.activeProfile)
  }
}

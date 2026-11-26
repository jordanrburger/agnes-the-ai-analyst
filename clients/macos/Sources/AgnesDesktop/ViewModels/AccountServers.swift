import AgnesCore
import Foundation

public struct ServerEntry: Identifiable, Equatable, Sendable {
  public let profile: String
  public let host: String
  public let email: String?
  public let isActive: Bool
  public let needsSignIn: Bool
  public let badge: Int?

  public var id: String { profile }
}

extension AccountModel {
  static let activeProfileKey = "agnesActiveProfile"

  public var supportsServers: Bool { !profilesUnsupported && !profiles.isEmpty }

  public var activeAccount: AgnesAccount? {
    guard let name = activeProfile else { return nil }
    return account(for: name)
  }

  public func account(for profile: String) -> AgnesAccount? {
    guard let row = profiles.first(where: { $0.name == profile }), let origin = row.origin else { return nil }
    return AgnesAccount(profile: row.name, origin: origin, email: row.email)
  }

  public func restClient(for profile: String? = nil) -> AgnesRESTClient? {
    guard let account = (profile ?? activeProfile).flatMap(account(for:)) else { return nil }
    return AgnesRESTClient(account: account, tokens: tokens, session: restSession)
  }

  public var servers: [ServerEntry] {
    profiles.compactMap { row in
      guard let account = account(for: row.name) else { return nil }
      return ServerEntry(
        profile: row.name, host: account.host, email: row.email, isActive: row.name == activeProfile,
        needsSignIn: rejectedProfiles.contains(row.name) || tokens.state(for: account) != .present,
        badge: serverBadges[row.name])
    }
  }

  public var activeServerHost: String? { activeAccount?.host }

  nonisolated static func chooseProfile(stored: String?, list: CLIProfileList) -> String {
    let names = Set(list.profiles.map(\.name))
    if let stored, names.contains(stored) { return stored }
    if let active = list.active, names.contains(active) { return active }
    return list.profiles.first?.name ?? AgnesProfileName.defaultProfile
  }

  nonisolated static func signInProfile(
    for origin: InstanceOrigin, profiles: [CLIProfileRow], active: String?
  ) -> String {
    let matching = profiles.filter { $0.origin == origin }
    if let name = matching.first(where: { $0.name == active })?.name ?? matching.first?.name { return name }
    if let row = profiles.first(where: { $0.name == active }), row.server == nil, !row.signedIn {
      return row.name
    }
    return AgnesProfileName.derive(for: origin, taken: Set(profiles.map(\.name)))
  }

  var needsProfileReconcile: Bool {
    guard !profilesUnsupported else { return false }
    guard let active = activeProfile, let row = profiles.first(where: { $0.name == active }), row.origin != nil
    else { return true }
    guard active != AgnesProfileName.defaultProfile else { return false }
    guard let directory = tokens.directory(for: active) else { return true }
    return !FileManager.default.fileExists(atPath: directory.path)
  }

  func reconcileProfiles(executable: URL) async {
    let list: CLIProfileList
    do {
      list = try await cli.profileList(executable: executable)
    } catch {
      if (error as? AgnesCLIError)?.isCommandUnavailable == true, activeProfile == nil {
        profilesUnsupported = true
      }
      return
    }
    guard !list.profiles.isEmpty else { return }
    profiles = list.profiles
    let chosen = Self.chooseProfile(
      stored: activeProfile ?? defaults.string(forKey: Self.activeProfileKey), list: list)
    guard chosen != activeProfile else { return }
    let wasBound = activeProfile != nil
    bind(profile: chosen)
    if wasBound { resetForProfileChange() }
  }

  func bind(profile: String) {
    activeProfile = profile
    profileSelection.set(profile)
    defaults.set(profile, forKey: Self.activeProfileKey)
  }

  public func refreshProfileList(executable: URL) async {
    guard !profilesUnsupported, let list = try? await cli.profileList(executable: executable),
      !list.profiles.isEmpty
    else { return }
    profiles = list.profiles
  }

  public func reloadServers(executable: URL?) async {
    if let executable, !isBusy { await refreshProfileList(executable: executable) }
    await loadServerBadges()
  }

  @discardableResult
  public func switchProfile(to name: String, executable: URL) async -> Bool {
    guard !isBusy else { return false }
    guard name != activeProfile, profiles.contains(where: { $0.name == name }), beginBusy() else { return true }
    bind(profile: name)
    resetForProfileChange()
    await performSignedInRefresh(executable: executable)
    endBusy()
    return true
  }

  @discardableResult
  public func addServer(typedAddress: String, executable: URL) async -> Bool {
    switch InstanceOrigin.parseTyped(typedAddress) {
    case .failure:
      setSignInFailure(Vocabulary.desktopInstanceAddressInvalid)
      return false
    case .success(let origin):
      return await signInServer(origin, executable: executable)
    }
  }

  @discardableResult
  public func signInServer(_ origin: InstanceOrigin, executable: URL, profile: String? = nil) async -> Bool {
    let name = profile ?? Self.signInProfile(for: origin, profiles: profiles, active: activeProfile)
    guard !isBusy else { return false }
    guard AgnesProfileName.isValid(name), beginBusy() else { return true }
    defer {
      signingInProfile = nil
      endBusy()
    }
    setSignInFailure(nil)
    signingInProfile = name
    do {
      try await cli.authLogin(
        executable: executable, target: SignInTarget(server: origin, profile: name, replace: false))
    } catch {
      if !(error is CancellationError) { setSignInFailure(error.localizedDescription) }
      await refreshProfileList(executable: executable)
      return true
    }
    rejectedProfiles.remove(name)
    await refreshProfileList(executable: executable)
    if name != activeProfile {
      bind(profile: name)
      resetForProfileChange()
    }
    await performSignedInRefresh(executable: executable)
    return true
  }

  public func signInAgain(profile: String, executable: URL) async {
    guard let account = account(for: profile) else { return }
    await signInServer(account.origin, executable: executable, profile: profile)
  }

  public func markSignedOut(profile: String) {
    rejectedProfiles.insert(profile)
    serverBadges[profile] = nil
  }

  public func handleREST(_ error: Error, profile: String) {
    guard let rest = error as? AgnesRESTError, rest.needsSignIn else { return }
    markSignedOut(profile: profile)
  }

  func loadServerBadges() async {
    badgeGeneration += 1
    let generation = badgeGeneration
    let clients = servers.filter { !$0.needsSignIn }.compactMap { restClient(for: $0.profile) }
    let results = await withTaskGroup(of: BadgeReading.self) { group in
      for client in clients {
        group.addTask {
          do {
            return BadgeReading(
              profile: client.account.profile, count: try await client.needsYouCount()?.needsYou, error: nil)
          } catch {
            return BadgeReading(profile: client.account.profile, count: nil, error: error as? AgnesRESTError)
          }
        }
      }
      var collected: [BadgeReading] = []
      for await result in group { collected.append(result) }
      return collected
    }
    guard generation == badgeGeneration else { return }
    var badges: [String: Int] = [:]
    for reading in results {
      if let count = reading.count { badges[reading.profile] = count }
      if let error = reading.error { handleREST(error, profile: reading.profile) }
    }
    serverBadges = badges
  }
}

struct BadgeReading: Sendable {
  let profile: String
  let count: Int?
  let error: AgnesRESTError?
}

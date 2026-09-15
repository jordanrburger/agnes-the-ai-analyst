import Foundation

/// The cache key every list and command result is keyed by (spec 3.9).
public struct WorkspaceKey: Hashable, Equatable, Sendable {
  public let accountId: String
  public let instanceId: String

  public init(accountId: String, instanceId: String) {
    self.accountId = accountId
    self.instanceId = instanceId
  }
}

public struct AccountFeatures: Decodable, Equatable, Sendable {
  public let canChat: Bool
  public let canAgentProfiles: Bool
  public let canNews: Bool
  public let passwordAuth: Bool
  public let dataApps: Bool

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    canChat = c.value(.canChat, default: false)
    canAgentProfiles = c.value(.canAgentProfiles, default: false)
    canNews = c.value(.canNews, default: false)
    passwordAuth = c.value(.passwordAuth, default: false)
    dataApps = c.value(.dataApps, default: false)
  }

  enum CodingKeys: String, CodingKey {
    case canChat, canAgentProfiles, canNews, passwordAuth, dataApps
  }
}

public struct AccountBrand: Decodable, Equatable, Sendable {
  public let name: String
}

public struct AccountInstance: Decodable, Equatable, Sendable {
  public let id: String
  public let webUrl: String
}

public struct AccountJourney: Decodable, Equatable, Sendable {
  public let started: Bool
  public let completedSteps: Int
  public let totalSteps: Int

  public var isComplete: Bool { totalSteps > 0 && completedSteps >= totalSteps }
  /// 0...1, for the rail card's progress ring.
  public var progress: Double {
    guard totalSteps > 0 else { return 0 }
    return min(1, Double(completedSteps) / Double(totalSteps))
  }
}

public struct AccountIdentity: Decodable, Equatable, Sendable {
  public let accountId: String
  public let name: String
  public let firstName: String
  public let email: String
  public let isAdmin: Bool
  public let adminElevated: Bool
  public let credential: String
  public let features: AccountFeatures
  public let brand: AccountBrand
  public let instance: AccountInstance
  public let journey: AccountJourney?

  public var workspaceKey: WorkspaceKey {
    WorkspaceKey(accountId: accountId, instanceId: instance.id)
  }

  /// Initials for the user card, derived from the display name.
  public var initials: String {
    let parts = name.split(separator: " ").prefix(2)
    return parts.compactMap { $0.first.map(String.init) }.joined().uppercased()
  }
}

public struct AuthStatus: Decodable, Equatable, Sendable {
  public let signedIn: Bool
  public let credential: String?
  public let accountId: String?
  public let instanceId: String?
  public let expiresAt: String?

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    signedIn = c.value(.signedIn, default: false)
    credential = try? c.decodeIfPresent(String.self, forKey: .credential)
    accountId = try? c.decodeIfPresent(String.self, forKey: .accountId)
    instanceId = try? c.decodeIfPresent(String.self, forKey: .instanceId)
    expiresAt = try? c.decodeIfPresent(String.self, forKey: .expiresAt)
  }

  enum CodingKeys: String, CodingKey {
    case signedIn, credential, accountId, instanceId, expiresAt
  }
}

public struct AuthLogoutResult: Decodable, Equatable, Sendable {
  /// Whether the server token was revoked too, or only the local credential
  /// removed — the sign-out copy says the latter, so this is reported, not
  /// assumed.
  public let serverTokenRevoked: Bool

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    serverTokenRevoked = c.value(.serverTokenRevoked, default: false)
  }

  enum CodingKeys: String, CodingKey { case serverTokenRevoked }
}

/// `agnes status --json`, enough to key the cache before `whoami` succeeds.
public struct CLIStatusReport: Decodable, Equatable, Sendable {
  public let apiUrl: String?
  public let accountId: String?
  public let instanceId: String?

  public var workspaceKey: WorkspaceKey? {
    guard let accountId, let instanceId else { return nil }
    return WorkspaceKey(accountId: accountId, instanceId: instanceId)
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    apiUrl = try? c.decodeIfPresent(String.self, forKey: .apiUrl)
    accountId = try? c.decodeIfPresent(String.self, forKey: .accountId)
    instanceId = try? c.decodeIfPresent(String.self, forKey: .instanceId)
  }

  enum CodingKeys: String, CodingKey { case apiUrl, accountId, instanceId }
}

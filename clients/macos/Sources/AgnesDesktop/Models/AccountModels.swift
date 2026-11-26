import AgnesCore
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

public enum Capability: String, CaseIterable, Sendable {
  case canChat = "can_chat"
  case canAgentProfiles = "can_agent_profiles"
  case canNews = "can_news"
  case canAgnesFeatures = "can_agnes_features"
  case passwordAuth = "password_auth"
  case dataApps = "data_apps"
  case canAgentConversations = "can_agent_conversations"
  case canAgentTopics = "can_agent_topics"
  case canChatChannels = "can_chat_channels"
  case canNotifications = "can_notifications"
  case canPersonalAgent = "can_personal_agent"
  case canArtifacts = "can_artifacts"
  case canWallet = "can_wallet"
  case canUserMemory = "can_user_memory"

  var camelCaseKey: String {
    let parts = rawValue.split(separator: "_")
    return parts.enumerated().map { index, part in
      index == 0 ? String(part) : part.prefix(1).uppercased() + part.dropFirst()
    }.joined()
  }
}

public enum CapabilityState: String, Equatable, Sendable {
  case on
  case off
  case unknown
}

public struct AccountFeatures: Decodable, Equatable, Sendable {
  private let values: [String: Bool]

  public init(from decoder: Decoder) throws {
    let raw = (try? decoder.singleValueContainer().decode([String: JSONValue].self)) ?? [:]
    values = raw.compactMapValues(\.boolValue)
  }

  init(values: [String: Bool]) {
    self.values = values
  }

  public static let empty = AccountFeatures(values: [:])

  public func state(_ capability: Capability) -> CapabilityState {
    guard let value = values[capability.rawValue] ?? values[capability.camelCaseKey] else {
      return .unknown
    }
    return value ? .on : .off
  }

  public func isOn(_ capability: Capability) -> Bool { state(capability) == .on }

  public var canChat: Bool { isOn(.canChat) }
  public var canAgentProfiles: Bool { isOn(.canAgentProfiles) }
  public var canNews: Bool { isOn(.canNews) }
  public var passwordAuth: Bool { isOn(.passwordAuth) }
  public var dataApps: Bool { isOn(.dataApps) }
}

public struct AccountBrand: Decodable, Equatable, Sendable {
  public let name: String
  public let short: String

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    name = c.value(.name, default: "")
    let wireShort: String = c.value(.short, default: "")
    short = wireShort.isEmpty ? name : wireShort
  }

  enum CodingKeys: String, CodingKey { case name, short }

  public static let empty = AccountBrand(name: "")

  init(name: String, short: String? = nil) {
    self.name = name
    self.short = short ?? name
  }
}

public struct AccountInstance: Decodable, Equatable, Sendable {
  public let id: String
  public let webUrl: String

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    id = c.value(.id, default: "")
    webUrl = c.value(.webUrl, default: "")
  }

  enum CodingKeys: String, CodingKey { case id, webUrl }

  public static let empty = AccountInstance(id: "", webUrl: "")

  init(id: String, webUrl: String) {
    self.id = id
    self.webUrl = webUrl
  }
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

/// `cli/commands/auth.py::whoami` (verified read-only on
/// `pd-desktop-web-ia-parity`) has a second real shape — the primary path's
/// `/api/me` body plus `"source": "server"`, but when the server cannot be
/// reached at all it falls back to decoding the stored JWT locally and
/// prints `{"email", "server", "token", "external_identity", "source":
/// "cached_token"}` instead, exiting 0. `AccountIdentity` used to be the
/// one model on this branch with no decoding tolerance (every sibling
/// hand-writes `init(from:)` with `decodeIfPresent` and defaults) — a
/// required key missing from the cached-token shape raised
/// `AgnesCLIError.invalidJSON`, and every screen showed "Agnes CLI returned
/// invalid JSON: …" instead of a usable offline state.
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
  public let conversations: ConversationSlots?
  /// The wire value verbatim — `"server"` on the primary path, `"cached_
  /// token"` on the offline JWT fallback. Defaults to `"server"` when
  /// absent (a CLI predating this field) rather than treating an unlabeled
  /// response as suspect.
  public let source: String
  public let server: String
  public let profile: String

  /// The offline fallback's sentinel `source` value — see this type's own
  /// doc comment. `AccountModel.refresh` checks this before ever trusting
  /// `accountId`/`instance`, both of which are meaningless placeholders on
  /// this path (the cached-token shape carries neither).
  public static let cachedTokenSource = "cached_token"

  public var isCachedTokenFallback: Bool { source == Self.cachedTokenSource }

  /// The same empty-id guard `CLIStatusReport.workspaceKey` has — the tolerant
  /// decode means `accountId`/`instance.id` default to `""` for ANY degenerate
  /// or truncated `whoami` body, not only the `cached_token` shape
  /// `isCachedTokenFallback` already gates on. Before this guard, a 200 body
  /// missing just `account_id` (no `source` field at all, say) would announce
  /// `WorkspaceKey("", "")` — the same phantom-key cache wipe already fixed
  /// for `status` — instead of raising `invalidJSON` as it did before that
  /// tolerance existed. `nil` here reads the same as `isCachedTokenFallback`: a
  /// caller must not trust `accountId`/`instance` and must not announce a
  /// workspace change.
  public var workspaceKey: WorkspaceKey? {
    guard !accountId.isEmpty, !instance.id.isEmpty else { return nil }
    return WorkspaceKey(accountId: accountId, instanceId: instance.id)
  }

  /// Initials for the user card, derived from the display name.
  public var initials: String {
    let parts = name.split(separator: " ").prefix(2)
    return parts.compactMap { $0.first.map(String.init) }.joined().uppercased()
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    accountId = c.value(.accountId, default: "")
    name = c.value(.name, default: "")
    firstName = c.value(.firstName, default: "")
    email = c.value(.email, default: "")
    isAdmin = c.value(.isAdmin, default: false)
    adminElevated = c.value(.adminElevated, default: false)
    credential = c.value(.credential, default: "")
    features = c.value(.features, default: .empty)
    brand = c.value(.brand, default: .empty)
    instance = c.value(.instance, default: .empty)
    journey = try? c.decodeIfPresent(AccountJourney.self, forKey: .journey)
    conversations = try? c.decodeIfPresent(ConversationSlots.self, forKey: .conversations)
    source = c.value(.source, default: "server")
    server = c.value(.server, default: "")
    profile = c.value(.profile, default: "")
  }

  enum CodingKeys: String, CodingKey {
    case accountId, name, firstName, email, isAdmin, adminElevated, credential, features, brand
    case instance, journey, conversations, source, server, profile
  }
}

public struct ConversationSlots: Decodable, Equatable, Sendable {
  public let running: Int
  public let limit: Int?
}

public struct AuthStatus: Decodable, Equatable, Sendable {
  public enum Server: Equatable, Sendable {
    case unreported
    case notConfigured
    case configured(String)
  }

  public let signedIn: Bool
  public let verified: Bool?
  public let credential: String?
  public let accountId: String?
  public let instanceId: String?
  public let expiresAt: String?
  public let profile: String?
  public let server: Server

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    signedIn = try c.decode(Bool.self, forKey: .signedIn)
    verified = try c.decodeIfPresent(Bool.self, forKey: .verified)
    credential = try? c.decodeIfPresent(String.self, forKey: .credential)
    accountId = try? c.decodeIfPresent(String.self, forKey: .accountId)
    instanceId = try? c.decodeIfPresent(String.self, forKey: .instanceId)
    expiresAt = try? c.decodeIfPresent(String.self, forKey: .expiresAt)
    profile = (try? c.decodeIfPresent(String.self, forKey: .profile)).flatMap { $0.isEmpty ? nil : $0 }
    if !c.contains(.server) {
      server = .unreported
    } else if let configured = try? c.decode(String.self, forKey: .server), !configured.isEmpty {
      server = .configured(configured)
    } else if (try? c.decodeNil(forKey: .server)) == true {
      server = .notConfigured
    } else {
      server = .unreported
    }
  }

  enum CodingKeys: String, CodingKey {
    case signedIn, verified, credential, accountId, instanceId, expiresAt, profile, server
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
  public let profile: String?
  public let accountId: String?
  public let instanceId: String?

  /// `cli/commands/status.py::_identity_for_status` deliberately returns
  /// `account_id: ""` / `instance_id: ""` when `/api/me` cannot be
  /// reached (verified read-only on `pd-desktop-web-ia-parity`) — its own
  /// docstring warns a wrong value here "would mix one workspace's cache
  /// with another's". An empty string is treated the same as absent, so
  /// two different accounts each offline never both key to
  /// `WorkspaceKey("", "")`.
  public var workspaceKey: WorkspaceKey? {
    guard let accountId, !accountId.isEmpty, let instanceId, !instanceId.isEmpty else {
      return nil
    }
    return WorkspaceKey(accountId: accountId, instanceId: instanceId)
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    apiUrl = try? c.decodeIfPresent(String.self, forKey: .apiUrl)
    profile = (try? c.decodeIfPresent(String.self, forKey: .profile))?.flatMap {
      $0.isEmpty ? nil : $0
    }
    accountId = try? c.decodeIfPresent(String.self, forKey: .accountId)
    instanceId = try? c.decodeIfPresent(String.self, forKey: .instanceId)
  }

  enum CodingKeys: String, CodingKey { case apiUrl, profile, accountId, instanceId }
}

public struct CLIProfileRow: Decodable, Equatable, Identifiable, Sendable {
  public let name: String
  public let server: String?
  public let email: String?
  public let signedIn: Bool

  public var id: String { name }

  public var origin: InstanceOrigin? {
    server.flatMap(AgnesProfileTokenReader.serverOrigin)
  }

  public init(name: String, server: String?, email: String?, signedIn: Bool) {
    self.name = name
    self.server = server
    self.email = email
    self.signedIn = signedIn
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    name = try c.decode(String.self, forKey: .name)
    server = (try? c.decodeIfPresent(String.self, forKey: .server)).flatMap { $0.isEmpty ? nil : $0 }
    email = (try? c.decodeIfPresent(String.self, forKey: .email)).flatMap { $0.isEmpty ? nil : $0 }
    signedIn = c.value(.signedIn, default: false)
  }

  enum CodingKeys: String, CodingKey { case name, server, email, signedIn }
}

public struct CLIProfileList: Decodable, Equatable, Sendable {
  public let active: String?
  public let profiles: [CLIProfileRow]

  public init(active: String?, profiles: [CLIProfileRow]) {
    self.active = active
    self.profiles = profiles
  }

  public init(from decoder: Decoder) throws {
    let c = try decoder.container(keyedBy: CodingKeys.self)
    active = try? c.decodeIfPresent(String.self, forKey: .active)
    let rows = (try? c.decode([Lenient].self, forKey: .profiles)) ?? []
    profiles = rows.compactMap(\.row).filter { AgnesProfileName.isValid($0.name) }
  }

  enum CodingKeys: String, CodingKey { case active, profiles }

  private struct Lenient: Decodable {
    let row: CLIProfileRow?
    init(from decoder: Decoder) throws { row = try? CLIProfileRow(from: decoder) }
  }
}

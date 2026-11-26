import Foundation

public struct AgnesProfileTokenReader: Sendable {
  public enum TokenState: Equatable, Sendable {
    case present
    case missing
    case otherServer
  }

  public static let configDirectoryVariable = "AGNES_CONFIG_DIR"
  static let tokenFileName = "token.json"
  static let profilesDirectoryName = "profiles"
  static let maxTokenFileBytes = 64 * 1024

  public let configBase: URL

  public init(configBase: URL) {
    self.configBase = configBase
  }

  public static func standard(
    environment: [String: String] = ProcessInfo.processInfo.environment,
    home: URL = URL(fileURLWithPath: NSHomeDirectory(), isDirectory: true)
  ) -> AgnesProfileTokenReader {
    if let custom = environment[configDirectoryVariable], !custom.isEmpty {
      return AgnesProfileTokenReader(configBase: URL(fileURLWithPath: custom, isDirectory: true))
    }
    return AgnesProfileTokenReader(
      configBase: home.appendingPathComponent(".config", isDirectory: true)
        .appendingPathComponent("agnes", isDirectory: true))
  }

  public func directory(for profile: String) -> URL? {
    guard AgnesProfileName.isValid(profile) else { return nil }
    if profile == AgnesProfileName.defaultProfile { return configBase }
    return configBase.appendingPathComponent(Self.profilesDirectoryName, isDirectory: true)
      .appendingPathComponent(profile, isDirectory: true)
  }

  public func tokenFile(for profile: String) -> URL? {
    directory(for: profile)?.appendingPathComponent(Self.tokenFileName, isDirectory: false)
  }

  public func state(for account: AgnesAccount) -> TokenState { read(account).state }

  public func token(for account: AgnesAccount) throws -> String {
    guard let token = read(account).token else { throw AgnesRESTError.notSignedIn }
    return token
  }

  private func read(_ account: AgnesAccount) -> (token: String?, state: TokenState) {
    guard let file = tokenFile(for: account.profile),
      let attributes = try? FileManager.default.attributesOfItem(atPath: file.path),
      (attributes[.size] as? NSNumber)?.intValue ?? 0 <= Self.maxTokenFileBytes,
      let data = try? Data(contentsOf: file),
      let value = try? JSONDecoder().decode(JSONValue.self, from: data)
    else { return (nil, .missing) }
    guard let token = value["access_token"]?.stringValue, !token.isEmpty else {
      return (nil, .missing)
    }
    guard let server = value["server"]?.stringValue, Self.serverOrigin(server) == account.origin else {
      return (nil, .otherServer)
    }
    return (token, .present)
  }

  public static func serverOrigin(_ server: String) -> InstanceOrigin? {
    var text = server.trimmingCharacters(in: .whitespacesAndNewlines)
    while text.hasSuffix("/") { text.removeLast() }
    guard case .success(let origin) = InstanceOrigin.parse(text) else { return nil }
    return origin
  }
}

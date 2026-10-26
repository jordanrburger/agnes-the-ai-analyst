import Foundation

/// A three-component CLI version, parsed out of whatever `agnes --version`
/// prints (Click's default is `agnes, version X.Y.Z`).
public struct AgnesCLIVersion: Comparable, Equatable, Sendable {
  public let major: Int
  public let minor: Int
  public let patch: Int

  public init(_ major: Int, _ minor: Int, _ patch: Int) {
    self.major = major
    self.minor = minor
    self.patch = patch
  }

  public init?(_ text: String) {
    // First `<digits>.<digits>.<digits>` run in the line; a pre-release
    // suffix is ignored rather than rejected.
    var digits: [Int] = []
    var current = ""
    var started = false
    for character in text {
      if character.isNumber {
        current.append(character)
        started = true
      } else if character == ".", started, !current.isEmpty {
        digits.append(Int(current) ?? 0)
        current = ""
      } else if started {
        if !current.isEmpty { digits.append(Int(current) ?? 0) }
        if digits.count >= 3 { break }
        digits = []
        current = ""
        started = false
      }
    }
    if !current.isEmpty, digits.count < 3 { digits.append(Int(current) ?? 0) }
    guard digits.count >= 3 else { return nil }
    self.init(digits[0], digits[1], digits[2])
  }

  public static func < (lhs: AgnesCLIVersion, rhs: AgnesCLIVersion) -> Bool {
    (lhs.major, lhs.minor, lhs.patch) < (rhs.major, rhs.minor, rhs.patch)
  }

  public var displayText: String { "\(major).\(minor).\(patch)" }
}

/// Every CLI command this desktop build needs, with the release that
/// introduced it (spec 8). A surface whose command is missing renders the
/// "Update the Agnes CLI" state for that surface only — never a blank list
/// and never a raw CLI usage error.
public enum CLICommandRequirement: String, CaseIterable, Sendable {
  case whoami
  case status
  case authStatus
  case libraryList
  case libraryShow
  case libraryMutate
  case libraryUpload
  case chatSuggestions
  case chatSessionCommands
  case chatSessionFiles
  case chatTranscript
  case agentCards
  case search
}

public enum CLIRequirements {
  /// The release that ships step 1 of this design (server + CLI, spec 8's
  /// landing order puts it before this desktop step). Every command below
  /// arrives together in it; the table stays per-command so a later split
  /// release only edits one row.
  public static let step1Release = AgnesCLIVersion(0, 102, 0)

  public static let minimumVersions: [CLICommandRequirement: AgnesCLIVersion] = [
    .whoami: step1Release,
    .status: step1Release,
    .authStatus: step1Release,
    .libraryList: step1Release,
    .libraryShow: step1Release,
    .libraryMutate: step1Release,
    .libraryUpload: step1Release,
    .chatSuggestions: step1Release,
    .chatSessionCommands: step1Release,
    .chatSessionFiles: step1Release,
    .chatTranscript: step1Release,
    .agentCards: step1Release,
    .search: step1Release,
  ]

  /// `nil` version (an unreadable `--version`) satisfies nothing: an unknown
  /// CLI is treated as too old, so the failure is a visible update notice
  /// rather than a command that errors at the worst moment.
  public static func isSatisfied(_ command: CLICommandRequirement, by version: AgnesCLIVersion?)
    -> Bool
  {
    guard let version, let minimum = minimumVersions[command] else { return false }
    return version >= minimum
  }
}

public enum CLIFeature: String, CaseIterable, Sendable {
  case agentConversations
  case inbox
  case standingInstructions
  case newChatSession
  case artifacts
  case channels
  case channelPostFile

  public var probePath: [String] {
    switch self {
    case .agentConversations: ["chat", "conversations"]
    case .inbox: ["notifications", "count"]
    case .standingInstructions: ["agent", "instructions", "list"]
    case .newChatSession: ["chat"]
    case .artifacts: ["artifact", "list"]
    case .channels: ["channel", "rail"]
    case .channelPostFile: ["channel", "post"]
    }
  }

  func probe(executable: URL, cli: any AgnesCLIProviding) async throws -> Bool {
    switch self {
    case .newChatSession:
      return try await cli.chatHelpText(executable: executable).contains("--new")
    case .artifacts:
      return try await cli.commandHelpText(executable: executable, path: probePath)
        .contains("--envelope")
    case .channelPostFile:
      return try await cli.commandHelpText(executable: executable, path: probePath)
        .contains("--file")
    case .agentConversations, .inbox, .standingInstructions, .channels:
      return try await cli.commandAvailable(executable: executable, path: probePath)
    }
  }
}

public enum CLIFeatureAvailability: Equatable, Sendable {
  case unknown
  case available
  case needsUpdate
}

@MainActor
public final class CLIFeatureProbe {
  public static let shared = CLIFeatureProbe()

  private struct Key: Hashable {
    let feature: CLIFeature
    let executable: String
    let modified: Date?
  }

  private var results: [Key: Bool] = [:]
  private var inFlight: [Key: Task<Bool?, Never>] = [:]

  public init() {}

  public func availability(
    _ feature: CLIFeature, executable: URL, cli: any AgnesCLIProviding
  ) async -> CLIFeatureAvailability {
    let key = Key(feature: feature, executable: executable.path, modified: Self.modified(executable))
    if let known = results[key] { return known ? .available : .needsUpdate }
    let task: Task<Bool?, Never>
    if let running = inFlight[key] {
      task = running
    } else {
      task = Task { try? await feature.probe(executable: executable, cli: cli) }
      inFlight[key] = task
    }
    let result = await task.value
    inFlight[key] = nil
    guard let result else { return .unknown }
    results[key] = result
    return result ? .available : .needsUpdate
  }

  public func reset() {
    results = [:]
  }

  private static func modified(_ executable: URL) -> Date? {
    let resolved = executable.resolvingSymlinksInPath()
    let attributes = try? FileManager.default.attributesOfItem(atPath: resolved.path)
    return attributes?[.modificationDate] as? Date
  }
}

import Foundation
import os

public final class CLIProfileSelection: Sendable {
  public static let shared = CLIProfileSelection()

  private let state = OSAllocatedUnfairLock<String?>(initialState: nil)

  public init() {}

  public var current: String? { state.withLock { $0 } }

  public func set(_ profile: String?) {
    state.withLock { $0 = profile }
  }

  public static func bound(_ arguments: [String], to profile: String?) -> [String] {
    guard let profile, !profile.isEmpty else { return arguments }
    return ["--profile", profile] + arguments
  }
}

public enum CLIProfileBinding: Equatable, Sendable {
  case active
  case unbound
  case named(String)
}

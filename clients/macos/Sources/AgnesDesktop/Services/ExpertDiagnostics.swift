import CryptoKit
import Foundation

struct ExpertDiagnosticsInput {
  var generatedAt: Date
  var appVersion: String
  var cliVersion: String?
  var accountID: String?
  var instanceID: String?
  var email: String?
  var credential: String?
  var features: AccountFeatures?
  var entries: [CLILogEntry]
}

enum ExpertDiagnostics {
  static let recentFailureLimit = 20

  private static let knownOperations: Set<String> = Set(
    CLIRedaction.commandPaths.map { $0.joined(separator: " ") })

  private static let knownCredentials: Set<String> = [
    "session", "user_pat", "stack_pat", "agent_pat",
  ]

  static func pseudonym(_ value: String?, prefix: String) -> String {
    guard let value, !value.isEmpty else { return "-" }
    let digest = SHA256.hash(data: Data(value.utf8))
    let hex = digest.map { String(format: "%02x", $0) }.joined()
    return prefix + "-" + hex.prefix(10)
  }

  static func safeOperation(_ operation: String) -> String {
    knownOperations.contains(operation) ? operation : "other"
  }

  static func safeErrorCode(_ code: String?) -> String? {
    guard let code else { return nil }
    let allowed = CharacterSet(charactersIn: "abcdefghijklmnopqrstuvwxyz0123456789_.-")
    guard !code.isEmpty, code.count <= 64,
      code.unicodeScalars.allSatisfy({ allowed.contains($0) })
    else { return "unrecognized" }
    return code
  }

  static func report(_ input: ExpertDiagnosticsInput) -> String {
    let timestamp = ISO8601DateFormatter()
    var lines: [String] = [
      "agnes-desktop-diagnostics",
      "generated_at: \(timestamp.string(from: input.generatedAt))",
      "app_version: \(input.appVersion)",
      "cli_version: \(input.cliVersion ?? "-")",
      "account: \(pseudonym(input.accountID, prefix: "acct"))",
      "instance: \(pseudonym(input.instanceID, prefix: "inst"))",
      "email: \(pseudonym(input.email, prefix: "user"))",
      "credential: \(input.credential.map { knownCredentials.contains($0) ? $0 : "other" } ?? "-")",
      "capabilities:",
    ]
    for capability in Capability.allCases {
      let state = input.features?.state(capability) ?? .unknown
      lines.append("  \(capability.rawValue): \(state.rawValue)")
    }
    lines.append("outcomes:")
    for outcome in CLILogEntry.Outcome.allCases {
      let count = input.entries.filter { $0.outcome == outcome }.count
      lines.append("  \(outcome.rawValue): \(count)")
    }
    let failures = input.entries.filter { $0.outcome != .ok && $0.outcome != .running }
      .suffix(recentFailureLimit)
    lines.append("recent_failures:")
    for entry in failures {
      var fields = [
        timestamp.string(from: entry.startedAt),
        safeOperation(entry.operation),
        entry.outcome.rawValue,
      ]
      if let code = safeErrorCode(entry.errorCode) { fields.append("error=\(code)") }
      if let exit = entry.exitStatus { fields.append("exit=\(exit)") }
      if let duration = entry.duration { fields.append("ms=\(Int((duration * 1000).rounded()))") }
      lines.append("  " + fields.joined(separator: " "))
    }
    return lines.joined(separator: "\n") + "\n"
  }
}

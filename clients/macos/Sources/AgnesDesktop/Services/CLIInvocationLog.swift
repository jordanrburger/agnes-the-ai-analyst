import AgnesCore
import Foundation

public struct CLILogEntry: Identifiable, Equatable, Sendable {
  public enum Outcome: String, Equatable, Sendable, CaseIterable {
    case running
    case ok
    case failed
    case cancelled
    case timedOut
  }

  public let id: UUID
  public let operation: String
  public let arguments: [String]
  public let startedAt: Date
  public internal(set) var duration: TimeInterval?
  public internal(set) var outcome: Outcome
  public internal(set) var exitStatus: Int32?
  public internal(set) var errorCode: String?
  public internal(set) var errorCategory: String?
  public internal(set) var standardOutputBytes: Int
  public internal(set) var standardErrorTail: String
  public internal(set) var capturedResponse: String?

  var retainedBytes: Int {
    256 + operation.utf8.count + arguments.reduce(0) { $0 + $1.utf8.count }
      + standardErrorTail.utf8.count + (capturedResponse?.utf8.count ?? 0)
  }

  public var copyText: String {
    var lines = [
      "\(operation) — \(outcome.rawValue)",
      "argv: agnes \(arguments.joined(separator: " "))",
      "started: \(ISO8601DateFormatter().string(from: startedAt))",
    ]
    if let duration { lines.append("duration: \(Int((duration * 1000).rounded())) ms") }
    if let exitStatus { lines.append("exit: \(exitStatus)") }
    if let errorCode { lines.append("error: \(errorCode)") }
    if let errorCategory { lines.append("category: \(errorCategory)") }
    lines.append("stdout: \(standardOutputBytes) bytes")
    if !standardErrorTail.isEmpty { lines.append("stderr:\n\(standardErrorTail)") }
    if let capturedResponse { lines.append("response:\n\(capturedResponse)") }
    return lines.joined(separator: "\n")
  }
}

public final class CLIInvocationLog: @unchecked Sendable {
  public static let shared = CLIInvocationLog()

  public static let maxEntries = 200
  public static let maxRetainedBytes = 2 * 1_024 * 1_024
  public static let standardErrorTailBytes = 2 * 1_024
  public static let standardErrorSummaryBytes = 300
  public static let maxCapturedResponseBytes = 128 * 1_024
  public static let captureWindow: TimeInterval = 5 * 60

  public struct Token: Sendable {
    let id: UUID
    let started: Date
    let secrets: [String]
    let isRead: Bool
  }

  private let lock = NSLock()
  private var entries: [CLILogEntry] = []
  private var captureUntil: Date?
  private var observers: [UUID: @Sendable () -> Void] = [:]
  private let clock: @Sendable () -> Date

  public init(clock: @escaping @Sendable () -> Date = { Date() }) {
    self.clock = clock
  }

  public func snapshot() -> [CLILogEntry] {
    lock.withLock { entries }
  }

  public var isCapturingResponses: Bool {
    lock.withLock { captureUntil.map { clock() < $0 } ?? false }
  }

  public var captureEndsAt: Date? {
    lock.withLock { captureUntil.flatMap { clock() < $0 ? $0 : nil } }
  }

  public func setCapturingResponses(_ enabled: Bool) {
    lock.withLock { captureUntil = enabled ? clock().addingTimeInterval(Self.captureWindow) : nil }
    notify()
  }

  public func clear() {
    lock.withLock {
      entries.removeAll()
      captureUntil = nil
    }
    notify()
  }

  @discardableResult
  public func observe(_ observer: @escaping @Sendable () -> Void) -> UUID {
    let id = UUID()
    lock.withLock { observers[id] = observer }
    return id
  }

  public func removeObserver(_ id: UUID) {
    lock.withLock { _ = observers.removeValue(forKey: id) }
  }

  public func begin(arguments: [String]) -> Token {
    let redacted = CLIRedaction.redact(arguments: arguments)
    let operation = CLIRedaction.operation(for: arguments)
    let started = clock()
    let entry = CLILogEntry(
      id: UUID(), operation: operation, arguments: redacted.arguments, startedAt: started,
      duration: nil, outcome: .running, exitStatus: nil, errorCode: nil, errorCategory: nil,
      standardOutputBytes: 0,
      standardErrorTail: "", capturedResponse: nil)
    lock.withLock {
      entries.append(entry)
      trim()
    }
    notify()
    return Token(
      id: entry.id, started: started, secrets: redacted.secrets,
      isRead: CLIRedaction.isReadOperation(operation, arguments: arguments))
  }

  public func finish(
    _ token: Token, outcome: CLILogEntry.Outcome, exitStatus: Int32?, standardOutput: String = "",
    standardOutputBytes: Int? = nil, standardError: String = ""
  ) {
    let window = CLIRedaction.tail(standardError, maxBytes: Self.standardErrorTailBytes * 4)
    let redacted = CLIRedaction.redact(text: window, secrets: token.secrets)
    let tail =
      isCapturingResponses
      ? CLIRedaction.tail(redacted, maxBytes: Self.standardErrorTailBytes)
      : CLIRedaction.tail(
        CLIRedaction.redactQuoted(redacted), maxBytes: Self.standardErrorSummaryBytes)
    let errorCode =
      outcome == .ok
      ? nil : Self.errorCode(standardError: standardError, standardOutput: standardOutput)
    let resolved: CLILogEntry.Outcome =
      outcome == .failed && Self.looksTimedOut(window) ? .timedOut : outcome
    let category = Self.errorCategory(outcome: resolved, errorCode: errorCode)
    let response =
      token.isRead && outcome == .ok && isCapturingResponses
      ? Self.capture(standardOutput, secrets: token.secrets) : nil
    let finishedAt = clock()
    lock.withLock {
      guard let index = entries.firstIndex(where: { $0.id == token.id }) else { return }
      entries[index].duration = finishedAt.timeIntervalSince(token.started)
      entries[index].outcome = resolved
      entries[index].exitStatus = exitStatus
      entries[index].errorCode = errorCode
      entries[index].errorCategory = category
      entries[index].standardOutputBytes = standardOutputBytes ?? standardOutput.utf8.count
      entries[index].standardErrorTail = tail
      entries[index].capturedResponse = response
      trim()
    }
    notify()
  }

  private func trim() {
    while entries.count > Self.maxEntries { entries.removeFirst() }
    var total = entries.reduce(0) { $0 + $1.retainedBytes }
    while total > Self.maxRetainedBytes, !entries.isEmpty {
      total -= entries.removeFirst().retainedBytes
    }
  }

  private func notify() {
    let callbacks = lock.withLock { Array(observers.values) }
    for callback in callbacks { callback() }
  }

  static func errorCode(standardError: String, standardOutput: String) -> String? {
    for stream in [standardError, standardOutput] {
      let trimmed = stream.trimmingCharacters(in: .whitespacesAndNewlines)
      guard trimmed.hasPrefix("{"),
        let value = try? JSONDecoder().decode(JSONValue.self, from: Data(trimmed.utf8)),
        let code = value["error"]?.stringValue
      else { continue }
      return code
    }
    return nil
  }

  static func errorCategory(outcome: CLILogEntry.Outcome, errorCode: String?) -> String? {
    switch outcome {
    case .running, .ok: return nil
    case .cancelled: return "cancelled"
    case .timedOut: return "timeout"
    case .failed: return errorCode == nil ? "process_error" : "typed_error"
    }
  }

  static func looksTimedOut(_ standardError: String) -> Bool {
    let lowered = standardError.lowercased()
    return lowered.contains("timed out") || lowered.contains("timeout")
      || lowered.contains("didn't respond within")
  }

  static func capture(_ standardOutput: String, secrets: [String]) -> String? {
    guard
      let value = try? JSONDecoder().decode(
        JSONValue.self, from: Data(standardOutput.utf8))
    else { return nil }
    let redacted = CLIRedaction.redact(json: value, secrets: secrets).prettyPrinted
    let data = Data(redacted.utf8)
    guard data.count > maxCapturedResponseBytes else { return redacted }
    return String(decoding: data.prefix(maxCapturedResponseBytes), as: UTF8.self) + "\n…"
  }
}

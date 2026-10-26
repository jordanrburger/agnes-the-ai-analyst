import AgnesCore
import Foundation

/// Everything needed to launch one `agnes chat --jsonl` child. Snapshotted per
/// connection: a Settings change applies to the next launch, never to a live one.
public struct ChatLaunch: Sendable, Equatable {
  public let executable: URL
  public let arguments: [String]
  public let environment: [String: String]

  public init(executable: URL, arguments: [String], environment: [String: String]) {
    self.executable = executable
    self.arguments = arguments
    self.environment = environment
  }
}

/// One stdin command. Every command carries an `op_id` — correlation only,
/// never an idempotency key, never a reason to retry.
public enum ChatCommand: Sendable, Equatable {
  case send(opID: String, input: String, interactive: Bool = false)
  case cancel(opID: String, targetOpID: String)
  case upload(opID: String, path: String, kind: String, asTable: String?)
  case history(opID: String)
  case historyPage(opID: String, before: String?, limit: Int?)
  case approve(opID: String, requestID: String, decision: String)
  case answer(opID: String, requestID: String, answers: [String: String]?)
  case exit(opID: String)

  public var opID: String {
    switch self {
    case .send(let id, _, _), .cancel(let id, _), .upload(let id, _, _, _),
      .history(let id), .historyPage(let id, _, _), .approve(let id, _, _), .answer(let id, _, _),
      .exit(let id):
      return id
    }
  }

  public var op: String {
    switch self {
    case .send: "send"
    case .cancel: "cancel"
    case .upload: "upload"
    case .history, .historyPage: "history"
    case .approve: "approve"
    case .answer: "answer"
    case .exit: "exit"
    }
  }

  /// The wire line, newline-terminated. Sorted keys keep it diffable in tests.
  public func jsonLine() throws -> Data {
    var object: [String: JSONValue] = [
      "op_id": .string(opID),
      "op": .string(op),
    ]
    switch self {
    case .send(_, let input, let interactive):
      object["input"] = .string(input)
      if interactive { object["interactive"] = .bool(true) }
    case .historyPage(_, let before, let limit):
      if let before { object["before"] = .string(before) }
      if let limit { object["limit"] = .number(Double(limit)) }
    case .approve(_, let requestID, let decision):
      object["request_id"] = .string(requestID)
      object["decision"] = .string(decision)
    case .answer(_, let requestID, let answers):
      object["request_id"] = .string(requestID)
      if let answers {
        object["answers"] = .object(answers.mapValues(JSONValue.string))
      } else {
        object["dismissed"] = .bool(true)
      }
    case .cancel(_, let targetOpID):
      object["target_op_id"] = .string(targetOpID)
    case .upload(_, let path, let kind, let asTable):
      object["path"] = .string(path)
      object["kind"] = .string(kind)
      if let asTable { object["as_table"] = .string(asTable) }
    case .history, .exit:
      break
    }
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    var data = try encoder.encode(JSONValue.object(object))
    data.append(0x0A)
    return data
  }
}

public enum ChatCommandError: Error, Equatable, Sendable {
  /// Refused locally against `HELLO.limits.stdin_line_bytes`.
  case lineTooLong(bytes: Int, limit: Int)
  /// The writer's bounded queue (16) is full — the caller backs off, never spins.
  case queueFull
  case closed
  case writeFailed(String)
}

/// Why the runner gave up on a live connection's stdout. Raised locally, never
/// on the wire; bounds are `ChatStdoutLimits`.
public enum ChatTransportError: Error, Equatable, Sendable {
  /// One stdout line (terminated or not) grew past `maxFrameBytes`.
  case frameTooLarge(bytes: Int, limit: Int)
  /// Stdout read but not yet consumed grew past `maxBacklogBytes`.
  case backlogExceeded(bytes: Int, limit: Int)

  public var message: String {
    switch self {
    case .frameTooLarge(let bytes, let limit):
      "The Agnes CLI sent a record larger than this app accepts "
        + "(\(Self.format(bytes)) or more, limit \(Self.format(limit))). The connection was closed."
    case .backlogExceeded(let bytes, let limit):
      "The Agnes CLI sent output faster than this app could process it "
        + "(\(Self.format(bytes)) queued, limit \(Self.format(limit))). The connection was closed."
    }
  }

  private static func format(_ bytes: Int) -> String {
    ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .binary)
  }
}

public enum ChatStartupError: Error, Equatable, Sendable {
  case launchFailed(String)
}

/// The stdin side of a connection. A protocol so `ChatModel` tests can watch
/// commands without a process.
public protocol ChatCommandWriting: Sendable {
  func send(_ command: ChatCommand) async throws
  /// Arms local validation against `HELLO.limits.stdin_line_bytes` once the
  /// controller has read it. `nil` means "unknown, do not pre-validate" —
  /// the writer starts this way, since the limit isn't known until `HELLO`
  /// arrives.
  func setStdinLineLimit(_ bytes: Int?)
}

/// `.graceful(cancelRunningTurn:)` carries the op id of the turn to cancel, or
/// `nil` for "do not cancel". `cancel` needs `target_op_id`, so a bare `Bool`
/// could not express the request.
public enum ShutdownPolicy: Sendable, Equatable {
  case graceful(cancelRunningTurn: String?)
  case forced
}

public enum ShutdownOutcome: Sendable, Equatable {
  /// The child exited on its own after `exit`.
  case graceful
  /// SIGTERM or SIGKILL was needed.
  case forced
  /// A turn was in flight and its `TURN_END` never arrived, or arrived with
  /// `remote_state: unknown` — the server may still be executing.
  case remoteExecutionUnknown
}

/// A live connection to one child process.
public struct ChatConnection: Sendable {
  /// Single-consumer by contract — `ChatSessionController` owns the one task.
  public let records: AsyncStream<ChatRecord>
  public let commands: any ChatCommandWriting
  /// Idempotent; repeat calls return the first outcome.
  public let shutdown: @Sendable (ShutdownPolicy) async -> ShutdownOutcome
  public let stderrTail: @Sendable () async -> String
  public let retainedStdoutBytes: @Sendable () async -> Int

  public init(
    records: AsyncStream<ChatRecord>,
    commands: any ChatCommandWriting,
    shutdown: @escaping @Sendable (ShutdownPolicy) async -> ShutdownOutcome,
    stderrTail: @escaping @Sendable () async -> String,
    retainedStdoutBytes: @escaping @Sendable () async -> Int
  ) {
    self.records = records
    self.commands = commands
    self.shutdown = shutdown
    self.stderrTail = stderrTail
    self.retainedStdoutBytes = retainedStdoutBytes
  }
}

public protocol ChatSessionRunning: Sendable {
  /// Throws `ChatStartupError.launchFailed` when `Process.run()` fails. A
  /// successful return means the child is running, not that `HELLO` arrived.
  func start(launch: ChatLaunch) async throws -> ChatConnection
}

/// Process-unique op ids: a short random prefix plus a counter.
public final class ChatOpIDGenerator: @unchecked Sendable {
  private let prefix = String(UUID().uuidString.prefix(8)).lowercased()
  private let lock = NSLock()
  private var counter = 0

  public init() {}

  public func next() -> String {
    lock.withLock {
      counter += 1
      return "\(prefix)-\(counter)"
    }
  }
}

import Foundation

// MARK: - Vocabularies

/// `TURN_END.outcome`. String-backed with an `.other` case: a new outcome in a
/// later CLI must render, not crash.
public enum TurnOutcome: Equatable, Sendable {
  case finished
  case runError
  case httpError
  case transportError
  case truncated
  case cancelledLocally
  case other(String)

  public init(_ raw: String) {
    switch raw {
    case "finished": self = .finished
    case "run_error": self = .runError
    case "http_error": self = .httpError
    case "transport_error": self = .transportError
    case "truncated": self = .truncated
    case "cancelled_locally": self = .cancelledLocally
    default: self = .other(raw)
    }
  }

  public var wireValue: String {
    switch self {
    case .finished: "finished"
    case .runError: "run_error"
    case .httpError: "http_error"
    case .transportError: "transport_error"
    case .truncated: "truncated"
    case .cancelledLocally: "cancelled_locally"
    case .other(let raw): raw
    }
  }
}

/// `TURN_END.request_state`.
public enum RequestState: Equatable, Sendable {
  case admitted
  case rejected
  case unknown
  case other(String)

  public init(_ raw: String) {
    switch raw {
    case "admitted": self = .admitted
    case "rejected": self = .rejected
    case "unknown": self = .unknown
    default: self = .other(raw)
    }
  }

  public var wireValue: String {
    switch self {
    case .admitted: "admitted"
    case .rejected: "rejected"
    case .unknown: "unknown"
    case .other(let raw): raw
    }
  }
}

/// `TURN_END.remote_state`. `stopped` is asserted only on `RUN_FINISHED`.
public enum RemoteState: Equatable, Sendable {
  case stopped
  case notStarted
  case unknown
  case other(String)

  public init(_ raw: String) {
    switch raw {
    case "stopped": self = .stopped
    case "not_started": self = .notStarted
    case "unknown": self = .unknown
    default: self = .other(raw)
    }
  }

  public var wireValue: String {
    switch self {
    case .stopped: "stopped"
    case .notStarted: "not_started"
    case .unknown: "unknown"
    case .other(let raw): raw
    }
  }
}

// MARK: - Payloads

public struct ChatLimits: Equatable, Sendable {
  /// Optional on purpose: a future CLI may stop publishing a limit, and
  /// inventing a value here would silently change what the client refuses.
  /// A `nil` limit means "unknown, do not pre-validate against it".
  public let stdinLineBytes: Int?
  public let historyMessages: Int?
  public let messageContentBytes: Int?
  public let eventPayloadBytes: Int?

  public init(
    stdinLineBytes: Int?,
    historyMessages: Int?,
    messageContentBytes: Int?,
    eventPayloadBytes: Int?
  ) {
    self.stdinLineBytes = stdinLineBytes
    self.historyMessages = historyMessages
    self.messageContentBytes = messageContentBytes
    self.eventPayloadBytes = eventPayloadBytes
  }
}

public struct ChatHello: Equatable, Sendable {
  public let protocolMajor: Int
  public let cliVersion: String
  public let capabilities: [String]
  public let limits: ChatLimits
  public let raw: JSONValue

  public init(protocolMajor: Int, cliVersion: String, capabilities: [String], limits: ChatLimits, raw: JSONValue) {
    self.protocolMajor = protocolMajor
    self.cliVersion = cliVersion
    self.capabilities = capabilities
    self.limits = limits
    self.raw = raw
  }
}

public struct ChatHistoryMessage: Equatable, Sendable, Identifiable {
  public let id: String
  public let role: String
  public let content: String
  public let toolCalls: JSONValue?
  public let createdAt: String?
  public let contentTruncated: Bool

  public init(
    id: String,
    role: String,
    content: String,
    toolCalls: JSONValue?,
    createdAt: String?,
    contentTruncated: Bool
  ) {
    self.id = id
    self.role = role
    self.content = content
    self.toolCalls = toolCalls
    self.createdAt = createdAt
    self.contentTruncated = contentTruncated
  }
}

public struct ChatSessionInfo: Equatable, Sendable {
  public let sessionID: String
  public let agentID: String?
  /// `null` on resume — the route only returns `agent_id`. Map it through
  /// `agnes agent list --json`.
  public let agentSlug: String?
  public let state: String
  public let resumed: Bool
  public let messages: [ChatHistoryMessage]
  public let historyTruncated: Bool
  public let agentPostSeq: Int?
  public let before: String?
  public let hasMore: Bool?

  public init(
    sessionID: String,
    agentID: String?,
    agentSlug: String?,
    state: String,
    resumed: Bool,
    messages: [ChatHistoryMessage],
    historyTruncated: Bool,
    agentPostSeq: Int? = nil,
    before: String? = nil,
    hasMore: Bool? = nil
  ) {
    self.sessionID = sessionID
    self.agentID = agentID
    self.agentSlug = agentSlug
    self.state = state
    self.resumed = resumed
    self.messages = messages
    self.historyTruncated = historyTruncated
    self.agentPostSeq = agentPostSeq
    self.before = before
    self.hasMore = hasMore
  }

  public var isArchived: Bool { state == "archived" }
  /// The one place "active" is spelled — `canSend` reads this instead of
  /// re-testing `state == "active"` itself.
  public var isSendable: Bool { state == "active" }
}

public struct ChatTurnEnd: Equatable, Sendable {
  public let opID: String
  public let outcome: TurnOutcome
  public let requestState: RequestState
  public let remoteState: RemoteState
  public let streamComplete: Bool
  public let droppedRecords: Int
  public let error: JSONValue?

  public init(
    opID: String,
    outcome: TurnOutcome,
    requestState: RequestState,
    remoteState: RemoteState,
    streamComplete: Bool,
    droppedRecords: Int,
    error: JSONValue?
  ) {
    self.opID = opID
    self.outcome = outcome
    self.requestState = requestState
    self.remoteState = remoteState
    self.streamComplete = streamComplete
    self.droppedRecords = droppedRecords
    self.error = error
  }

  /// The protocol's uncertainty rule, in one place: a turn that was not
  /// refused before admission and whose remote state the CLI cannot assert.
  public var marksSessionUncertain: Bool {
    requestState != .rejected && remoteState == .unknown
  }

  /// On `outcome == .httpError`, the server's typed error code lives at
  /// `error.body.detail.code` — verified against `rejected_409.jsonl`'s
  /// real shape
  /// (`{"status":409,"body":{"detail":{"code":"turn_in_flight"}}}`) and the
  /// CLI's own classification of a caught server 409
  /// (`chat_jsonl.py:330-333`). `nil` for any other outcome, or a shape
  /// this build does not recognize.
  public var httpErrorCode: String? {
    error?["body"]?["detail"]?["code"]?.stringValue
  }
}

public struct ChatCLIError: Equatable, Sendable {
  public let opID: String?
  public let op: String?
  public let code: String
  public let message: String
  public let reason: String?
  public let status: Int?
  public let body: JSONValue?
  public let rejectedOpID: String?
  public let uncertainOpID: String?

  public init(
    opID: String?,
    op: String?,
    code: String,
    message: String,
    reason: String?,
    status: Int?,
    body: JSONValue?,
    rejectedOpID: String?,
    uncertainOpID: String?
  ) {
    self.opID = opID
    self.op = op
    self.code = code
    self.message = message
    self.reason = reason
    self.status = status
    self.body = body
    self.rejectedOpID = rejectedOpID
    self.uncertainOpID = uncertainOpID
  }
}

public struct ChatFatal: Equatable, Sendable {
  public let code: String
  public let message: String
  public let status: Int?
  public let body: JSONValue?
  public let sessionID: String?

  public init(code: String, message: String, status: Int?, body: JSONValue?, sessionID: String?) {
    self.code = code
    self.message = message
    self.status = status
    self.body = body
    self.sessionID = sessionID
  }
}

// MARK: - Events

public enum AGUIEvent: Equatable, Sendable {
  case runStarted
  case textDelta(String)
  case textEnd(String)
  case toolCallStart(name: String, args: JSONValue?)
  case toolCallEnd(result: JSONValue?)
  case runFinished
  case runError(message: String, code: String?)
  /// The CLI's oversized-payload placeholder (`event_payload_bytes` exceeded).
  case truncated(type: String, bytes: Int)
  case other(type: String, raw: JSONValue)
}

// MARK: - Records

public enum ChatRecord: Equatable, Sendable {
  case hello(ChatHello)
  case session(ChatSessionInfo)
  case event(opID: String?, sseID: String?, event: AGUIEvent, raw: JSONValue)
  case turnEnd(ChatTurnEnd)
  case opResult(opID: String?, op: String, result: JSONValue)
  case cliError(ChatCLIError)
  case fatal(ChatFatal)
  case cliExit(reason: String, exitCode: Int, sessionID: String?)
  /// A record type this client does not know. Kept, never dropped.
  case unknownRecord(type: String, raw: JSONValue)
  /// A line that is not a JSON object, or is not valid UTF-8.
  case malformedLine(String)
  /// Local, not on the wire: the OS reported the child's exit status.
  case processExited(Int32)
  /// Local, not on the wire: the runner refused the child's stdout
  /// (`ChatStdoutLimits`) and is shutting the child down. Nothing the child
  /// wrote after this point is delivered; `processExited` still follows.
  case transportFailed(ChatTransportError)
}

// MARK: - Decoder

public enum ChatRecordDecoder {
  /// Decodes one framed line. Never throws and never returns `nil`: anything
  /// unparseable becomes `.malformedLine` so the evidence survives.
  public static func decode(line: Data) -> ChatRecord {
    guard let text = String(data: line, encoding: .utf8) else {
      return .malformedLine("<\(line.count) bytes of invalid UTF-8>")
    }
    guard
      let value = try? JSONDecoder().decode(JSONValue.self, from: line),
      let object = value.objectValue,
      let type = object["type"]?.stringValue
    else {
      return .malformedLine(text)
    }

    let opID = object["op_id"]?.stringValue

    switch type {
    case "HELLO":
      return .hello(
        ChatHello(
          protocolMajor: object["protocol"]?.intValue ?? 0,
          cliVersion: object["cli_version"]?.stringValue ?? "",
          capabilities: (object["capabilities"]?.arrayValue ?? []).compactMap(\.stringValue),
          limits: ChatLimits(
            stdinLineBytes: object["limits"]?["stdin_line_bytes"]?.intValue,
            historyMessages: object["limits"]?["history_messages"]?.intValue,
            messageContentBytes: object["limits"]?["message_content_bytes"]?.intValue,
            eventPayloadBytes: object["limits"]?["event_payload_bytes"]?.intValue
          ),
          raw: value
        ))

    case "SESSION":
      return .session(decodeSession(object, fallbackSessionID: nil))

    case "EVENT":
      let eventValue = object["event"] ?? .null
      return .event(
        opID: opID,
        sseID: object["sse_id"]?.stringValue,
        event: decodeEvent(eventValue),
        raw: value
      )

    case "TURN_END":
      guard let opID else { return .malformedLine(text) }
      return .turnEnd(
        ChatTurnEnd(
          opID: opID,
          outcome: TurnOutcome(object["outcome"]?.stringValue ?? ""),
          requestState: RequestState(object["request_state"]?.stringValue ?? ""),
          remoteState: RemoteState(object["remote_state"]?.stringValue ?? ""),
          // Missing `stream_complete` must be read as "something may be
          // lost", never silently "complete" — the guardrail direction that
          // stops sooner.
          streamComplete: object["stream_complete"]?.boolValue ?? false,
          droppedRecords: object["dropped_records"]?.intValue ?? 0,
          error: object["error"].flatMap { $0.isNull ? nil : $0 }
        ))

    case "OP_RESULT":
      return .opResult(
        opID: opID,
        op: object["op"]?.stringValue ?? "",
        result: object["result"] ?? .null
      )

    case "CLI_ERROR":
      return .cliError(
        ChatCLIError(
          opID: opID,
          op: object["op"]?.stringValue,
          code: object["code"]?.stringValue ?? "",
          message: object["message"]?.stringValue ?? "",
          reason: object["reason"]?.stringValue,
          status: object["status"]?.intValue,
          body: object["body"].flatMap { $0.isNull ? nil : $0 },
          rejectedOpID: object["rejected_op_id"]?.stringValue,
          uncertainOpID: object["uncertain_op_id"]?.stringValue
        ))

    case "FATAL":
      return .fatal(
        ChatFatal(
          code: object["code"]?.stringValue ?? "",
          message: object["message"]?.stringValue ?? "",
          status: object["status"]?.intValue,
          body: object["body"].flatMap { $0.isNull ? nil : $0 },
          sessionID: object["session_id"]?.stringValue
        ))

    case "CLI_EXIT":
      return .cliExit(
        reason: object["reason"]?.stringValue ?? "",
        exitCode: object["exit_code"]?.intValue ?? 0,
        sessionID: object["session_id"]?.stringValue
      )

    default:
      return .unknownRecord(type: type, raw: value)
    }
  }

  /// `OP_RESULT` for `history` carries the same item shape and caps as
  /// `SESSION`, so both paths decode through one function.
  public static func decodeHistoryResult(_ result: JSONValue) -> ChatSessionInfo? {
    guard let object = result.objectValue else { return nil }
    return decodeSession(object, fallbackSessionID: "")
  }

  private static func decodeSession(
    _ object: [String: JSONValue],
    fallbackSessionID: String?
  ) -> ChatSessionInfo {
    ChatSessionInfo(
      sessionID: object["session_id"]?.stringValue ?? fallbackSessionID ?? "",
      agentID: object["agent_id"]?.stringValue,
      agentSlug: object["agent_slug"]?.stringValue,
      state: object["state"]?.stringValue ?? "active",
      resumed: object["resumed"]?.boolValue ?? false,
      messages: (object["messages"]?.arrayValue ?? []).enumerated()
        .map { decodeHistoryMessage(index: $0.offset, value: $0.element) },
      historyTruncated: object["history_truncated"]?.boolValue ?? false,
      agentPostSeq: object["agent_post_seq"]?.intValue,
      before: object["before"].flatMap { $0.isNull ? nil : $0.stringValue },
      hasMore: object["has_more"]?.boolValue
    )
  }

  private static func decodeHistoryMessage(index: Int, value: JSONValue) -> ChatHistoryMessage {
    ChatHistoryMessage(
      // A random UUID fallback would churn row identity on every re-decode
      // of the same history (a new resume, a fresh `history` command). The
      // position within the message array is stable across those, unlike a
      // random id, so a message missing `id` still keeps one place in the
      // transcript rather than a new bubble every time.
      //
      // Residual weakness (should not be reachable: the server always sends
      // `id`): this positional id is shared by `SESSION` and the `history`
      // `OP_RESULT` (`decodeHistoryResult` below), and the history window is
      // capped at the last N messages — once that window slides, `hist-0`
      // names a different message than it used to. Reconciliation
      // should key its diffing on `(role, createdAt, content)` for any row
      // with this synthetic id shape rather than trusting id stability alone.
      id: value["id"]?.stringValue ?? "hist-\(index)",
      role: value["role"]?.stringValue ?? "unknown",
      content: value["content"]?.stringValue ?? "",
      toolCalls: value["tool_calls"].flatMap { $0.isNull ? nil : $0 },
      createdAt: value["created_at"]?.stringValue,
      contentTruncated: value["content_truncated"]?.boolValue ?? false
    )
  }

  static func decodeEvent(_ value: JSONValue) -> AGUIEvent {
    guard let object = value.objectValue, let type = object["type"]?.stringValue else {
      return .other(type: "", raw: value)
    }
    if object["truncated"]?.boolValue == true {
      return .truncated(type: type, bytes: object["bytes"]?.intValue ?? 0)
    }
    switch type {
    case "RUN_STARTED": return .runStarted
    case "TEXT_MESSAGE_CONTENT": return .textDelta(object["delta"]?.stringValue ?? "")
    case "TEXT_MESSAGE_END": return .textEnd(object["content"]?.stringValue ?? "")
    case "TOOL_CALL_START":
      return .toolCallStart(name: object["name"]?.stringValue ?? "tool", args: object["args"])
    case "TOOL_CALL_END": return .toolCallEnd(result: object["result"])
    case "RUN_FINISHED": return .runFinished
    case "RUN_ERROR":
      return .runError(
        message: object["message"]?.stringValue ?? "run error",
        code: object["code"]?.stringValue
      )
    default: return .other(type: type, raw: value)
    }
  }
}

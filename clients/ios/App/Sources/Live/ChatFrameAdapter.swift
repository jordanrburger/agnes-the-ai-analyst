import AgnesCore
import Foundation

enum TransportSignal: Equatable, Sendable {
  case ready(turnInFlight: Bool?)
  case acknowledged(clientMsgID: String?, messageID: String?, duplicate: Bool)
  case submissionRefused(clientMsgID: String?, reason: String, message: String?, persisted: Bool)
  case pong(turnInFlight: Bool?)
  case turnState(turnID: String?, outcome: String?, execState: String?)
  case fullRefresh
  case cancelResult(outcome: String?)
  case cancelled
  case questionAnswerRefused(requestID: String, reason: String?)
  case sessionRefused(kind: String, message: String?, clientMsgID: String?, persisted: Bool)
  case activity(kind: String, tool: String?)
}

enum ChatFrameOutput: Equatable, Sendable {
  case event(AGUIEvent, raw: JSONValue)
  case signal(TransportSignal)
}

struct ChatFrameAdapter: Equatable, Sendable {
  private static let cardRequestTypes: Set<String> = ["approval_request", "question_request"]
  private static let cardResolutionTypes: Set<String> = ["approval_resolved", "question_resolved"]
  static let sessionRefusalKinds: Set<String> = [
    "session_runtime_unavailable", "session_plugins_changed", "session_plugins_unverifiable",
    "session_awaiting_import", "computer_start_failed", "agent_deleted",
  ]

  private(set) var lastSeq = 0
  private(set) var turnID: String?
  private var openedCards: Set<String> = []
  private var resolvedCards: Set<String> = []

  init() {}

  mutating func reset() {
    lastSeq = 0
    turnID = nil
    openedCards = []
    resolvedCards = []
  }

  mutating func adapt(_ frame: JSONValue) -> [ChatFrameOutput] {
    guard let type = frame["type"]?.stringValue else { return [] }
    let isCardFrame = Self.cardRequestTypes.contains(type) || Self.cardResolutionTypes.contains(type)
    if let seq = frame["seq"]?.intValue {
      if seq <= lastSeq, !isCardFrame { return [] }
      lastSeq = max(lastSeq, seq)
    }
    if let turn = frame["turn_id"]?.stringValue, !turn.isEmpty { turnID = turn }
    switch type {
    case "ready", "runner_ready":
      return [.signal(.ready(turnInFlight: frame["turn_in_flight"]?.boolValue))]
    case "token":
      guard let text = frame["text"]?.stringValue, !text.isEmpty else { return [] }
      return [event(.textDelta(text), ["type": .string("TEXT_MESSAGE_CONTENT"), "delta": .string(text)])]
    case "assistant_message":
      let content = frame["content"]?.stringValue ?? ""
      var raw: [String: JSONValue] = ["type": .string("TEXT_MESSAGE_END"), "content": .string(content)]
      if let sources = frame["sources"], !sources.isNull { raw["sources"] = sources }
      if let artifacts = frame["artifacts"], !artifacts.isNull { raw["artifacts"] = artifacts }
      return [event(.textEnd(content), raw)]
    case "activity":
      guard let kind = frame["kind"]?.stringValue, !kind.isEmpty else { return [] }
      return [.signal(.activity(kind: kind, tool: frame["tool"]?.stringValue))]
    case "tool_call":
      let name = frame["tool"]?.stringValue ?? "tool"
      let args = frame["args"]
      var raw: [String: JSONValue] = ["type": .string("TOOL_CALL_START"), "name": .string(name)]
      raw["args"] = args
      raw["tool_use_id"] = frame["tool_use_id"]
      return [event(.toolCallStart(name: name, args: args), raw)]
    case "tool_result":
      var raw: [String: JSONValue] = ["type": .string("TOOL_CALL_END")]
      raw["result"] = frame["result"]
      raw["name"] = frame["tool"]
      raw["tool_use_id"] = frame["tool_use_id"]
      return [event(.toolCallEnd(result: frame["result"]), raw)]
    case "approval_request", "question_request":
      guard let requestID = frame["request_id"]?.stringValue, !requestID.isEmpty,
        !openedCards.contains(requestID), !resolvedCards.contains(requestID)
      else { return [] }
      openedCards.insert(requestID)
      let aguiType = type == "approval_request" ? InteractiveCardDecoder.approvalRequest : InteractiveCardDecoder.questionRequest
      let keys = type == "approval_request"
        ? ["request_id", "tool", "command", "reason", "plan", "timeout_seconds", "tool_use_id", "preview", "decidable", "owner_check"]
        : ["request_id", "questions", "timeout_seconds"]
      return [card(aguiType, frame: frame, keys: keys)]
    case "approval_resolved", "question_resolved":
      guard let requestID = frame["request_id"]?.stringValue, !requestID.isEmpty,
        !resolvedCards.contains(requestID)
      else { return [] }
      resolvedCards.insert(requestID)
      let aguiType = type == "approval_resolved" ? InteractiveCardDecoder.approvalResolved : InteractiveCardDecoder.questionResolved
      return [card(aguiType, frame: frame, keys: ["request_id", "decision", "answers", "reason", "tool_use_id"])]
    case "done":
      return [event(.runFinished, ["type": .string("RUN_FINISHED")])]
    case "cancelled":
      return [.signal(.cancelled)]
    case "error":
      return [errorOutput(frame)]
    case "user_message_ack":
      return [
        .signal(
          .acknowledged(
            clientMsgID: frame["client_msg_id"]?.stringValue,
            messageID: frame["message_id"]?.stringValue,
            duplicate: frame["duplicate"]?.boolValue ?? false))
      ]
    case "user_message_nack":
      return [
        .signal(
          .submissionRefused(
            clientMsgID: frame["client_msg_id"]?.stringValue,
            reason: frame["reason"]?.stringValue ?? "refused", message: nil, persisted: false))
      ]
    case "pong":
      return [.signal(.pong(turnInFlight: frame["turn_in_flight"]?.boolValue))]
    case "turn_state":
      return [
        .signal(
          .turnState(
            turnID: frame["turn_id"]?.stringValue, outcome: frame["outcome"]?.stringValue,
            execState: frame["exec_state"]?.stringValue))
      ]
    case "full_refresh":
      return [.signal(.fullRefresh)]
    case "cancel_result":
      return [.signal(.cancelResult(outcome: frame["outcome"]?.stringValue))]
    case "question_answer_refused", "approval_decision_refused":
      guard let requestID = frame["request_id"]?.stringValue, !requestID.isEmpty else { return [] }
      return [.signal(.questionAnswerRefused(requestID: requestID, reason: frame["reason"]?.stringValue))]
    default:
      return []
    }
  }

  private func event(_ event: AGUIEvent, _ raw: [String: JSONValue]) -> ChatFrameOutput {
    .event(event, raw: .object(raw))
  }

  private func card(_ aguiType: String, frame: JSONValue, keys: [String]) -> ChatFrameOutput {
    var raw: [String: JSONValue] = ["type": .string(aguiType)]
    for key in keys {
      if let value = frame[key], !value.isNull { raw[key] = value }
    }
    return .event(.other(type: aguiType, raw: .object(raw)), raw: .object(raw))
  }

  private func errorOutput(_ frame: JSONValue) -> ChatFrameOutput {
    let code = frame["code"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 } ?? frame["kind"]?.stringValue
    let message = frame["message"]?.stringValue ?? code ?? "error"
    let clientMsgID = frame["client_msg_id"]?.stringValue
    if let code, Self.sessionRefusalKinds.contains(code) {
      let text = frame["message"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 }
      return .signal(
        .sessionRefused(
          kind: code, message: text, clientMsgID: clientMsgID, persisted: frame["persisted"]?.boolValue ?? false))
    }
    if let persisted = frame["persisted"]?.boolValue, clientMsgID != nil || !persisted {
      return .signal(
        .submissionRefused(
          clientMsgID: clientMsgID, reason: code ?? "error", message: message, persisted: persisted))
    }
    if clientMsgID != nil {
      return .signal(
        .submissionRefused(clientMsgID: clientMsgID, reason: code ?? "error", message: message, persisted: false))
    }
    var raw: [String: JSONValue] = ["type": .string("RUN_ERROR"), "message": .string(message)]
    if let code { raw["code"] = .string(code) }
    if let requestID = frame["request_id"]?.stringValue, !requestID.isEmpty {
      raw["request_id"] = .string(requestID)
      if let state = frame["card_state"]?.stringValue, !state.isEmpty { raw["card_state"] = .string(state) }
    }
    return .event(.runError(message: message, code: code), raw: .object(raw))
  }
}

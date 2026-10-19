import Foundation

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

  public static func decode(_ value: JSONValue) -> AGUIEvent {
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

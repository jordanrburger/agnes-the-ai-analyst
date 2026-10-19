import AgnesCore
import Foundation

enum CLIRedaction {
  static let commandPaths: [[String]] = [
    ["agent", "instructions", "add"], ["agent", "instructions", "edit"],
    ["agent", "instructions", "list"], ["agent", "instructions", "remove"],
    ["agent", "instructions", "undo"],
    ["agent", "instructions"], ["agent", "list"], ["agent", "usage"],
    ["artifact", "channel", "list"], ["artifact", "comments"], ["artifact", "comment"],
    ["artifact", "list"], ["artifact", "read"], ["artifact", "show"], ["artifact", "versions"],
    ["artifact", "watch", "add"], ["artifact", "watch", "list"], ["artifact", "watch", "remove"],
    ["auth", "login"], ["auth", "logout"], ["auth", "status"],
    ["channel", "messages"], ["channel", "post"], ["channel", "rail"], ["channel", "read"],
    ["channel", "show"], ["channel", "thread", "close"], ["channel", "thread", "create"],
    ["channel", "thread", "list"], ["channel", "thread", "reopen"], ["channel", "turn"],
    ["chat", "conversation", "read"], ["chat", "conversations"],
    ["chat", "sessions", "archive"], ["chat", "sessions", "delete"],
    ["chat", "sessions", "files", "download"], ["chat", "sessions", "files"],
    ["chat", "sessions", "pin"], ["chat", "sessions", "rename"],
    ["chat", "sessions", "unarchive"], ["chat", "sessions", "unpin"],
    ["chat", "sessions"], ["chat", "suggestions"], ["chat", "topic", "close"],
    ["chat", "topic", "new"], ["chat", "topic", "read"], ["chat", "topic", "rename"],
    ["chat", "topic", "reopen"], ["chat", "topics"],
    ["chat", "transcript"],
    ["library", "add"], ["library", "list"], ["library", "remove"], ["library", "show"],
    ["library", "upload"],
    ["notifications", "count"], ["notifications", "list"], ["notifications", "read"],
    ["notifications", "seen"], ["notifications", "unread"],
    ["search"], ["status"], ["whoami"], ["chat"],
  ]

  static let contentFlags: Set<String> = [
    "--once", "--query", "--to", "--title", "--message", "--prompt", "--text",
    "--body", "--token", "--password", "--file", "--path", "--content", "--note",
  ]

  static let contentPositionalsAfter: [String: Int] = [
    "chat sessions rename": 1, "chat topic new": 1, "chat topic rename": 1,
    "agent instructions add": 1, "agent instructions edit": 2, "channel post": 1,
    "artifact comment": 1, "library upload": 0, "artifact show": 1, "artifact versions": 1,
    "artifact comments": 1, "artifact read": 1, "artifact watch add": 1, "artifact watch list": 1,
    "artifact watch remove": 2, "channel thread create": 1, "channel show": 1,
    "channel thread list": 1, "channel thread close": 1, "channel thread reopen": 1,
    "channel turn": 1,
  ]

  static let mutatingOperations: Set<String> = [
    "agent instructions", "agent instructions add", "agent instructions edit", "artifact comment",
    "artifact watch add", "artifact watch remove",
    "auth login", "auth logout", "channel post", "channel read", "channel thread create",
    "channel thread close", "channel thread reopen", "chat", "chat conversation read",
    "chat topic new", "chat topic rename", "chat topic close", "chat topic reopen",
    "agent instructions remove", "agent instructions undo",
    "chat sessions archive", "chat sessions delete", "chat sessions files download",
    "chat sessions pin", "chat sessions rename", "chat sessions unarchive", "chat sessions unpin",
    "chat topic read", "library add", "library remove", "library upload", "notifications read",
    "notifications seen", "notifications unread",
  ]

  private static let tokenPrefixes = ["agnes_", "sk-", "ghp_", "gho_", "xoxb-", "xoxp-", "eyJ"]

  static func operation(for arguments: [String]) -> String {
    let match = commandPaths.first { path in
      arguments.count >= path.count && Array(arguments.prefix(path.count)) == path
    }
    if let match { return match.joined(separator: " ") }
    return arguments.first { !$0.hasPrefix("-") } ?? ""
  }

  static func isReadOperation(_ operation: String, arguments: [String]) -> Bool {
    if mutatingOperations.contains(operation) { return false }
    if operation == "channel turn", arguments.contains("--stop") { return false }
    return !arguments.contains("--once")
  }

  static func placeholder(for value: String) -> String {
    "<redacted:\(value.count) chars>"
  }

  struct RedactedArguments: Equatable {
    let arguments: [String]
    let secrets: [String]
  }

  static func redact(arguments: [String]) -> RedactedArguments {
    let operationName = operation(for: arguments)
    let operationLength = operationName.split(separator: " ").count
    let keptPositionals = contentPositionalsAfter[operationName]
    var positionalIndex = 0
    var output: [String] = []
    var secrets: [String] = []
    var afterTerminator = false
    var redactNext = false
    for (index, argument) in arguments.enumerated() {
      if index < operationLength, !afterTerminator {
        output.append(argument)
        continue
      }
      if redactNext || (afterTerminator && keptPositionals == nil) {
        redactNext = false
        output.append(placeholder(for: argument))
        secrets.append(argument)
        continue
      }
      if argument == "--", !afterTerminator {
        afterTerminator = true
        output.append(argument)
        continue
      }
      if !afterTerminator, argument.hasPrefix("--"), let equals = argument.firstIndex(of: "=") {
        let flag = String(argument[..<equals])
        let value = String(argument[argument.index(after: equals)...])
        if contentFlags.contains(flag) || looksSensitive(value) {
          output.append(flag + "=" + placeholder(for: value))
          secrets.append(value)
        } else {
          output.append(argument)
        }
        continue
      }
      if !afterTerminator, argument.hasPrefix("-") {
        output.append(argument)
        redactNext = contentFlags.contains(argument)
        continue
      }
      let isContent = keptPositionals.map { positionalIndex >= $0 } ?? false
      positionalIndex += 1
      if isContent || looksSensitive(argument) {
        output.append(placeholder(for: argument))
        secrets.append(argument)
      } else {
        output.append(argument)
      }
    }
    return RedactedArguments(arguments: output, secrets: secrets)
  }

  static func looksSensitive(_ value: String) -> Bool {
    if value.contains("/") || value.hasPrefix("~") { return true }
    if value.contains(where: \.isWhitespace) { return true }
    if tokenPrefixes.contains(where: { value.hasPrefix($0) }) { return true }
    return value.count > 64
  }

  private static let patterns: [(NSRegularExpression, String)] = [
    (#"eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*"#, "<redacted:jwt>"),
    (#"(?i)\b(bearer|token|basic)\s+[A-Za-z0-9._~+/=-]{8,}"#, "$1 <redacted>"),
    (
      #"(?i)("?(?:token|secret|password|api[_-]?key|authorization|cookie)"?\s*[:=]\s*"?)[^\s",}]+"#,
      "$1<redacted>"
    ),
    (#"\b(?:agnes_|sk-|ghp_|gho_|xoxb-|xoxp-)[A-Za-z0-9_-]{6,}"#, "<redacted:token>"),
    (#"(https?://[^\s?"']+)\?[^\s"']*"#, "$1?<redacted>"),
    (#"(?:/Users|/home|/private|/var/folders|/tmp|/Volumes)/[^\s"':,]+"#, "<redacted:path>"),
  ].compactMap { pattern, template in
    (try? NSRegularExpression(pattern: pattern)).map { ($0, template) }
  }

  static func redact(text: String, secrets: [String] = []) -> String {
    var result = text
    for secret in secrets.sorted(by: { $0.count > $1.count }) where secret.count >= 3 {
      result = result.replacingOccurrences(of: secret, with: placeholder(for: secret))
    }
    for (regex, template) in patterns {
      let range = NSRange(result.startIndex..., in: result)
      result = regex.stringByReplacingMatches(
        in: result, options: [], range: range, withTemplate: template)
    }
    return result
  }

  private static let quoted = try? NSRegularExpression(
    pattern: "\"[^\"]*\"|'[^']*'|\u{201C}[^\u{201D}]*\u{201D}|\u{2018}[^\u{2019}]*\u{2019}")

  static func redactQuoted(_ text: String) -> String {
    guard let quoted else { return text }
    let range = NSRange(text.startIndex..., in: text)
    return quoted.stringByReplacingMatches(
      in: text, options: [], range: range, withTemplate: "<redacted:quoted>")
  }

  static func tail(_ text: String, maxBytes: Int) -> String {
    let data = Data(text.utf8)
    guard data.count > maxBytes else { return text }
    return String(decoding: data.suffix(maxBytes), as: UTF8.self)
  }

  static let sensitiveKeys: Set<String> = [
    "token", "secret", "password", "api_key", "apikey", "authorization", "cookie", "content",
    "text", "body", "prompt", "message", "delta", "answer", "markdown", "html", "value",
    "path", "name", "filename", "file_name", "title", "snippet", "query", "head_summary",
    "summary", "search_snippet", "artifact_title", "status_note", "note", "exact", "prefix",
    "suffix", "url",
  ]

  static func redact(json: JSONValue, secrets: [String]) -> JSONValue {
    switch json {
    case .object(let fields):
      var redacted: [String: JSONValue] = [:]
      for (key, value) in fields {
        if sensitiveKeys.contains(key.lowercased()), case .string(let text) = value {
          redacted[key] = .string(placeholder(for: text))
        } else {
          redacted[key] = redact(json: value, secrets: secrets)
        }
      }
      return .object(redacted)
    case .array(let items):
      return .array(items.map { redact(json: $0, secrets: secrets) })
    case .string(let text):
      return .string(redact(text: text, secrets: secrets))
    default:
      return json
    }
  }
}

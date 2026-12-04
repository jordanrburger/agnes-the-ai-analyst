import Foundation

public enum ApprovalDecision: String, CaseIterable, Sendable {
  case allow
  case allowSession = "allow_session"
  case deny
}

public struct ApprovalRequest: Equatable, Sendable {
  public let tool: String?
  public let command: String?
  public let reason: String?
  public let plan: String?
  public var preview: String? = nil
  public var decidable: Bool = false
  public var ownerCheck: Bool = true

  public static let previewLimit = 240

  public static func previewText(_ value: JSONValue?) -> String? {
    guard let value, value.objectValue != nil else { return nil }
    let lines = ["headline", "summary", "title", "body"].lazy.compactMap { key -> String? in
      let line = value[key]?.stringValue?.split(whereSeparator: \.isNewline).first.map(String.init)
      return line.flatMap { $0.trimmingCharacters(in: .whitespaces).isEmpty ? nil : $0 }
    }
    let artifact = value["artifact_title"]?.stringValue.flatMap { $0.isEmpty ? nil : $0 }
    let text: String
    switch (artifact, lines.first) {
    case (let artifact?, let line?): text = "\(artifact): \(line)"
    case (let artifact?, nil): text = artifact
    case (nil, let line?): text = line
    case (nil, nil): return nil
    }
    return cut(text, limit: previewLimit)
  }

  public static func cut(_ text: String, limit: Int) -> String {
    text.count > limit ? String(text.prefix(limit - 1)) + "…" : text
  }
}

public struct QuestionOption: Equatable, Sendable, Identifiable {
  public let label: String
  public let description: String?
  public var id: String { label }
}

public struct QuestionPrompt: Equatable, Sendable, Identifiable {
  public let index: Int
  public let question: String
  public let header: String?
  public let options: [QuestionOption]
  public let multiSelect: Bool
  public let allowsOther: Bool
  public var id: Int { index }
}

public struct QuestionAnswerDraft: Equatable, Sendable {
  public var selected: [String] = []
  public var other: String = ""

  public init(selected: [String] = [], other: String = "") {
    self.selected = selected
    self.other = other
  }

  public var answer: String {
    var parts = selected
    let typed = other.trimmingCharacters(in: .whitespacesAndNewlines)
    if !typed.isEmpty { parts.append(typed) }
    return parts.joined(separator: ", ")
  }
}

public enum InteractiveCardKind: Equatable, Sendable {
  case approval(ApprovalRequest)
  case question([QuestionPrompt])
}

public enum InteractiveCardPhase: Equatable, Sendable {
  case awaiting
  case sending(opID: String)
  case delivered
  case uncertain
  case resolved(decision: String, answers: [String: String])
  case deliveryFailed
  case expired
  case retired

  public var acceptsInput: Bool { self == .awaiting }

  public var isOutstanding: Bool {
    switch self {
    case .awaiting, .sending, .delivered, .uncertain: true
    case .resolved, .deliveryFailed, .expired, .retired: false
    }
  }
}

public struct InteractiveCard: Equatable, Sendable {
  public let requestID: String
  public let turnOpID: String?
  public let kind: InteractiveCardKind
  public let timeoutSeconds: Int?
  public var phase: InteractiveCardPhase = .awaiting
  public var notice: String?

  public init(
    requestID: String, turnOpID: String?, kind: InteractiveCardKind, timeoutSeconds: Int?,
    phase: InteractiveCardPhase = .awaiting, notice: String? = nil
  ) {
    self.requestID = requestID
    self.turnOpID = turnOpID
    self.kind = kind
    self.timeoutSeconds = timeoutSeconds
    self.phase = phase
    self.notice = notice
  }

  public var isApproval: Bool {
    if case .approval = kind { return true }
    return false
  }
}

public enum InteractiveCardEvent: Equatable, Sendable {
  case request(InteractiveCard)
  case resolved(requestID: String, decision: String, answers: [String: String])
  case deliveryFailed(requestID: String)
}

public enum InteractiveCardDecoder {
  public static let approvalRequest = "APPROVAL_REQUEST"
  public static let approvalResolved = "APPROVAL_RESOLVED"
  public static let questionRequest = "QUESTION_REQUEST"
  public static let questionResolved = "QUESTION_RESOLVED"
  static let deliveryFailedState = "delivery_failed"

  public static func decode(type: String, raw: JSONValue, turnOpID: String?) -> InteractiveCardEvent? {
    let event = raw["event"] ?? raw
    guard let requestID = event["request_id"]?.stringValue, !requestID.isEmpty else { return nil }
    switch type {
    case approvalRequest:
      let request = ApprovalRequest(
        tool: event["tool"]?.stringValue,
        command: event["command"]?.stringValue,
        reason: event["reason"]?.stringValue,
        plan: event["plan"]?.stringValue,
        preview: ApprovalRequest.previewText(event["preview"]),
        decidable: event["decidable"]?.boolValue == true,
        ownerCheck: event["owner_check"]?.boolValue != false)
      return .request(
        InteractiveCard(
          requestID: requestID, turnOpID: turnOpID, kind: .approval(request),
          timeoutSeconds: event["timeout_seconds"]?.intValue))
    case questionRequest:
      let prompts = (event["questions"]?.arrayValue ?? []).enumerated().compactMap {
        index, value -> QuestionPrompt? in
        guard let text = value["question"]?.stringValue, !text.isEmpty else { return nil }
        let options = (value["options"]?.arrayValue ?? []).compactMap { option -> QuestionOption? in
          guard let label = option["label"]?.stringValue, !label.isEmpty else { return nil }
          return QuestionOption(label: label, description: option["description"]?.stringValue)
        }
        return QuestionPrompt(
          index: index, question: text, header: value["header"]?.stringValue, options: options,
          multiSelect: value["multiSelect"]?.boolValue ?? false,
          allowsOther: value["allowOther"]?.boolValue ?? true)
      }
      guard !prompts.isEmpty else { return nil }
      return .request(
        InteractiveCard(
          requestID: requestID, turnOpID: turnOpID, kind: .question(prompts),
          timeoutSeconds: event["timeout_seconds"]?.intValue))
    case approvalResolved, questionResolved:
      var answers: [String: String] = [:]
      for (key, value) in event["answers"]?.objectValue ?? [:] {
        if let text = value.stringValue { answers[key] = text }
      }
      return .resolved(
        requestID: requestID, decision: event["decision"]?.stringValue ?? "", answers: answers)
    case "RUN_ERROR":
      guard event["card_state"]?.stringValue == deliveryFailedState else { return nil }
      return .deliveryFailed(requestID: requestID)
    default:
      return nil
    }
  }

  public static func answers(for prompts: [QuestionPrompt], drafts: [Int: QuestionAnswerDraft])
    -> [String: String]?
  {
    var result: [String: String] = [:]
    for prompt in prompts {
      let answer = drafts[prompt.index]?.answer ?? ""
      guard !answer.isEmpty else { return nil }
      result[prompt.question] = answer
    }
    return result.isEmpty ? nil : result
  }
}

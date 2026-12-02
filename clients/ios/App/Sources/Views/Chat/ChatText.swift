import AgnesCore
import SwiftUI

enum ChatText {
  static let latest = "Latest"
  static let latestHint = "Scroll to the newest message"
  static let copy = "Copy"
  static let copied = "Copied"
  static let copyCode = "Copy code"
  static let copySource = "Copy source"
  static let copyData = "Copy data"
  static let expand = "Expand"
  static let done = "Done"
  static let diagram = "Diagram"
  static let picture = "Picture"
  static let chart = "Chart"
  static let imageUnavailable = "The picture could not be loaded."
  static let suggestions = "Suggested next steps"
  static let sources = "Sources"
  static let assumptions = "Assumptions"
  static let usedToAnswer = "Used to answer"
  static let namedInAnswer = "Named in the answer"
  static let namedNotChecked = "Named in the answer, not checked"
  static let notCheckedNote = "The answer named these, but nothing opened them while answering."
  static let ownJudgment = "own judgment"
  static let madeInAnswer = "Made in this answer"
  static let downloading = "Downloading…"
  static let downloadFailed = "Could not download the file. Try again."
  static let newArtifact = "New artifact"
  static let open = "Open"
  static let artifactsInConversation = "Artifacts in this conversation"
  static let attachedArtifacts = "Attached artifacts"
  static let attachedFiles = "Attached files"
  static let aboutRun = "About a scheduled run"
  static let selection = "Selection from the document"
  static let yourView = "Your view"
  static let taskDone = "Done"
  static let taskOpen = "Not done"

  static func count(_ value: Int, _ one: String, _ many: String) -> String {
    "\(value) \(value == 1 ? one : many)"
  }

  static func version(_ number: Int) -> String { "Version \(number)" }

  static func onOwnJudgment(_ count: Int) -> String { "\(count) on own judgment" }

  static func notChecked(_ count: Int) -> String { "\(count) not checked" }

  static let kindWords: [String: String] = [
    "table": "table", "metric": "metric", "glossary": "glossary", "document": "document", "artifact": "artifact",
    "memory": "memory item", "decision": "company decision", "assumption": "assumes",
  ]

  static let originLabels: [String: String] = [
    "user": "from your question", "definition": "from a definition", "data": "data gap",
    "judgment": "own judgment",
  ]

  static let originNotStated = "origin not stated"
}

struct ChatEnvironment {
  var api: AgnesAPI?
  var sessionID: String?
}

private struct ChatEnvironmentKey: EnvironmentKey {
  static let defaultValue = ChatEnvironment()
}

extension EnvironmentValues {
  var chat: ChatEnvironment {
    get { self[ChatEnvironmentKey.self] }
    set { self[ChatEnvironmentKey.self] = newValue }
  }
}

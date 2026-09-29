import SwiftUI
import XCTest

@testable import AgnesDesktop

final class InspectorComponentsTests: XCTestCase {

  /// The five inspector building blocks must be reachable from any screen, not
  /// private to the one-shot runs view — the chat inspector reuses all of them.
  func testInspectorComponentsAreConstructibleOutsideTheirOriginalView() {
    _ = InspectorHeading(title: "Turn", subtitle: "op 7f3a-1")
    _ = InspectorMetric(label: "Outcome", value: "finished")
    _ = CodeBlock(text: "{\n  \"ok\": true\n}")
    _ = InspectorEmpty(icon: "tray", title: "Nothing yet", message: "Send a message to begin.")
    _ = InspectorEventRow(
      event: AgentRunEvent(
        sequence: 1,
        type: "TOOL_CALL_START",
        title: "Tool call",
        detail: "agnes_query",
        rawJSON: "{}"
      )
    )
  }
}

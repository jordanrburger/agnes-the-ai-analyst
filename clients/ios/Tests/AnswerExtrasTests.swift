import AgnesCore
import XCTest

@testable import AgnesPhone

@MainActor
final class AnswerExtrasTests: XCTestCase {
  private func json(_ text: String) -> JSONValue {
    try! JSONDecoder().decode(JSONValue.self, from: Data(text.utf8))
  }

  func testActivityFrameBecomesASignal() {
    var adapter = ChatFrameAdapter()
    XCTAssertEqual(
      adapter.adapt(json(#"{"type":"activity","kind":"tool_input","tool":"mcp__agnes__query","seq":1}"#)),
      [.signal(.activity(kind: "tool_input", tool: "mcp__agnes__query"))])
    XCTAssertEqual(adapter.adapt(json(#"{"type":"activity","seq":2}"#)), [])
  }

  func testAssistantMessageCarriesSourcesAndArtifacts() {
    var adapter = ChatFrameAdapter()
    let outputs = adapter.adapt(
      json(#"{"type":"assistant_message","content":"Hi","sources":{"claims":[]},"artifacts":[],"seq":1}"#))
    guard case .event(_, let raw) = outputs.first else { return XCTFail("expected an event") }
    XCTAssertEqual(raw["sources"], .object(["claims": .array([])]))
    XCTAssertEqual(raw["artifacts"], .array([]))
  }

  func testHistoryKeepsSourcesAndFilesOnTheAnswer() {
    let page = HistoryPage.decode(
      json(
        #"{"messages":[{"id":"u1","role":"user","content":"Q"},{"id":"a1","role":"assistant","content":"A","#
          + #""files":[{"name":"out.csv","path":"outputs/out.csv","size_bytes":12}],"#
          + #""sources":{"claims":[{"kind":"table","ref":"in.c.orders","verified":true}]}}]}"#))
    let items = ConversationModel.items(from: page)
    XCTAssertEqual(items.map(\.id), ["u1", "a1"])
    XCTAssertEqual(AnswerExtras.files(items[1].raw?["files"]).map(\.name), ["out.csv"])
    XCTAssertEqual(AnswerExtras.claims(items[1].raw?["sources"]).map(\.label), ["Orders"])
  }

  func testHidesHelperScriptsUnlessThatIsAllThereIs() {
    let mixed = json(#"[{"name":"run.py","path":"outputs/run.py","size_bytes":1},{"name":"report.pdf","path":"outputs/report.pdf","size_bytes":2048}]"#)
    XCTAssertEqual(AnswerExtras.files(mixed).map(\.name), ["report.pdf"])
    XCTAssertEqual(AnswerExtras.files(mixed).first?.kind, "PDF")
    let scripts = json(#"[{"name":"run.py","path":"outputs/run.py","size_bytes":1}]"#)
    XCTAssertEqual(AnswerExtras.files(scripts).map(\.name), ["run.py"])
  }

  func testReadsAnArtifactCardFromACreateResult() {
    let result = json(
      #"{"content":[{"type":"text","text":"{\"id\":\"art1\",\"head_version\":1,\"url\":\"https://agnes.example/p/abc123\",\"title\":\"Q3\",\"instance_audience\":\"private\"}"}]}"#)
    let card = AnswerExtras.artifactResult(tool: "mcp__agnes__artifact_create", args: nil, result: result)
    XCTAssertEqual(card?.id, "art1")
    XCTAssertEqual(card?.title, "Q3")
    XCTAssertEqual(card?.meta, "New artifact · Private")
  }

  func testReadsAnArtifactCardFromAnUpdateResultAndRefusesOthers() {
    let update = json(#"{"artifact_id":"art1","number":3,"url":"https://agnes.example/p/abc123"}"#)
    let card = AnswerExtras.artifactResult(
      tool: "mcp__agnes__artifact_update", args: .object(["title": .string("Plan")]), result: update)
    XCTAssertEqual(card?.title, "Plan")
    XCTAssertEqual(card?.meta, "Version 3")
    XCTAssertNil(AnswerExtras.artifactResult(tool: "mcp__other__artifact_update", args: nil, result: update))
    XCTAssertNil(AnswerExtras.artifactResult(tool: "mcp__agnes__artifact_get", args: nil, result: update))
    let badURL = json(#"{"artifact_id":"art1","number":3,"url":"https://agnes.example/artifacts/art1"}"#)
    XCTAssertNil(AnswerExtras.artifactResult(tool: "mcp__agnes__artifact_update", args: nil, result: badURL))
  }

  func testSuggestionWithABlankGoesToTheComposer() {
    XCTAssertEqual(AnswerExtras.resolvedBlanks("Compare {{month}} with last year"), "Compare month with last year")
    XCTAssertNil(AnswerExtras.resolvedBlanks("Compare with last year"))
  }
}

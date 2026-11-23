import SwiftUI
import XCTest

@testable import AgnesPhone

final class ListDetailTests: XCTestCase {
  func testRoutesSelectTheirRow() {
    let agent = ScreenRoute.agent(AgentRoute(slug: "analyst", name: "Analyst", threadID: "t1", nonce: 2))
    let artifact = ScreenRoute.artifact(ArtifactRoute(id: "a1", title: "Plan"))
    XCTAssertEqual(agent.agentSlug, "analyst")
    XCTAssertNil(agent.artifactID)
    XCTAssertEqual(artifact.artifactID, "a1")
    XCTAssertNil(artifact.agentSlug)
  }

  func testColumnsDivideAtTheHingeOnlyWhenItCrossesTheMiddle() {
    XCTAssertEqual(ColumnSplit.make(width: 951, division: nil), ColumnSplit(listWidth: 320, gap: 1))
    XCTAssertEqual(ColumnSplit.make(width: 600, division: nil), ColumnSplit(listWidth: 240, gap: 1))
    XCTAssertEqual(ColumnSplit.make(width: 951, division: 456...496), ColumnSplit(listWidth: 456, gap: 40))
    XCTAssertEqual(ColumnSplit.make(width: 951, division: 100...140), ColumnSplit(listWidth: 320, gap: 1))
  }

  @MainActor
  func testTranscriptKeepsTheBlockThatFillsTheScreen() {
    let frames = [
      "above": CGRect(x: 0, y: -500, width: 300, height: 450),
      "reading": CGRect(x: 0, y: -50, width: 300, height: 900),
      "below": CGRect(x: 0, y: 850, width: 300, height: 100),
    ]
    XCTAssertEqual(
      TranscriptPlace.target(frames: frames, atBottom: false, height: 400), .block("reading", fraction: 0.1))
    XCTAssertEqual(TranscriptPlace.target(frames: frames, atBottom: true, height: 400), .bottom)
    XCTAssertNil(TranscriptPlace.target(frames: [:], atBottom: false, height: 400))
  }

  @MainActor
  func testOpenScreenSurvivesWidthChanges() {
    let log = ModelLog()
    let host = UIHostingController(rootView: FoldProbe(log: log))
    let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 951, height: 669))
    window.rootViewController = host
    window.isHidden = false
    for width in [UIUserInterfaceSizeClass.compact, .regular, .compact, .regular] {
      host.traitOverrides.horizontalSizeClass = width
      RunLoop.main.run(until: Date().addingTimeInterval(0.5))
    }
    XCTAssertEqual(log.created, 1)
    window.isHidden = true
  }
}

private final class ModelLog {
  var created = 0
}

private struct FoldProbe: View {
  let log: ModelLog
  @State private var path: [ScreenRoute] = [.agent(AgentRoute(slug: "analyst", name: "Analyst"))]

  var body: some View {
    ListDetailView(path: $path, emptyText: "", emptySymbol: "bell") {
      List { Text("row") }
    } detail: { _ in
      FoldProbeScreen(log: log)
    }
  }
}

private struct FoldProbeScreen: View {
  let log: ModelLog
  @State private var made = false

  var body: some View {
    Text("screen").onAppear {
      guard !made else { return }
      made = true
      log.created += 1
    }
  }
}

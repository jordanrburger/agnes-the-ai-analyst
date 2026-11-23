import AgnesCore
import SwiftUI
import XCTest

@testable import AgnesPhone

final class ListDetailTests: XCTestCase {
  func testColumnsDivideAtTheHinge() {
    let open = CGSize(width: 951, height: 669)
    let plain = ColumnSplit(listLength: 320, gap: 1)
    XCTAssertEqual(ColumnSplit.make(size: open, divisions: []), plain)
    XCTAssertEqual(
      ColumnSplit.make(size: open, divisions: [CGRect(x: 456, y: 0, width: 40, height: 669)]),
      ColumnSplit(listLength: 456, gap: 40))
    XCTAssertEqual(
      ColumnSplit.make(size: open, divisions: [CGRect(x: 100, y: 0, width: 40, height: 669)]), plain)
    XCTAssertEqual(
      ColumnSplit.make(
        size: CGSize(width: 669, height: 951), divisions: [CGRect(x: 0, y: 456, width: 669, height: 40)]),
      ColumnSplit(vertical: true, listLength: 456, gap: 40))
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
  func testAScrollAwayIsNeverKeptAsTheBottom() {
    let frame = CGRect(x: 0, y: -50, width: 300, height: 900)
    let place = TranscriptPlace()
    place.record(atBottom: true, height: 400)
    place.record("reading", frame)
    place.record(atBottom: false, height: 400)
    place.settle()
    XCTAssertEqual(place.settled, .bottom)
    place.settle(now: Date().addingTimeInterval(TranscriptPlace.grace + 0.1))
    XCTAssertEqual(place.settled, .block("reading", fraction: 0.1))

    let dragged = TranscriptPlace()
    dragged.record(atBottom: true, height: 400)
    dragged.record("reading", frame)
    dragged.userScroll(true)
    dragged.record(atBottom: false, height: 400)
    XCTAssertEqual(dragged.hold(), .block("reading", fraction: 0.1))
  }

  @MainActor
  private func eventually(_ condition: () -> Bool) async -> Bool {
    for _ in 0..<5_000 {
      if condition() { return true }
      try? await Task.sleep(nanoseconds: 1_000_000)
    }
    return condition()
  }

  @MainActor
  func testTheListPlaceRecordsAgainWhenRowsArriveLate() async {
    let place = ListPlace()
    place.record("b", 10)
    let settled = await eventually { place.top == "b" }
    XCTAssertTrue(settled)
    place.hold()
    var scrolled: [String] = []
    place.restore(firstRow: "a") { scrolled.append($0) }
    XCTAssertEqual(scrolled, [])
    place.record("a", 10)
    let restored = await eventually { scrolled == ["b"] }
    XCTAssertTrue(restored)
    let recordsAgain = await eventually {
      place.record("a", 5)
      return place.top == "a"
    }
    XCTAssertTrue(recordsAgain)
  }

  @MainActor
  func testOnlyTheReaderStopsTheTranscriptFromFollowing() throws {
    guard #available(iOS 18.0, *) else { throw XCTSkip("needs scroll phases") }
    let place = TranscriptPlace()
    place.record(atBottom: true, height: 400)
    place.record(atBottom: false, height: 200)
    XCTAssertTrue(place.follows)
    place.userScroll(true)
    XCTAssertFalse(place.follows)
    place.record(atBottom: false, height: 200)
    place.userScroll(false)
    XCTAssertFalse(place.follows)
    place.followBottom()
    XCTAssertTrue(place.follows)
  }

  @MainActor
  func testASecondFoldKeepsTheFirstTarget() {
    let place = TranscriptPlace()
    XCTAssertEqual(place.hold(), .bottom)
    place.record("reading", CGRect(x: 0, y: -50, width: 300, height: 900))
    place.record(atBottom: false, height: 400)
    place.settle(now: Date().addingTimeInterval(5))
    XCTAssertEqual(place.hold(), .bottom)
    place.release()
    XCTAssertEqual(place.hold(), .block("reading", fraction: 0.1))
  }

  @MainActor
  func testAnOlderAgentListNeverOverwritesANewerOneOrALocalRead() async {
    let backend = SlowAgentList()
    let model = AgentListModel()
    let older = Task { await model.load(api: backend, onUnauthorized: {}) }
    while await backend.waitingCount() < 1 { await Task.yield() }
    let newer = Task { await model.load(api: backend, onUnauthorized: {}) }
    while await backend.waitingCount() < 2 { await Task.yield() }
    model.markRead(sessionID: "s1", seq: 5)
    await backend.answer(1, name: "Newer")
    await newer.value
    await backend.answer(0, name: "Older")
    await older.value
    XCTAssertEqual(model.rows.map(\.agent.name), ["Newer"])
    XCTAssertEqual(model.rows.first?.hasUnread, false)
    XCTAssertNil(model.error)
  }

  @MainActor
  func testOpenScreenSurvivesWidthChanges() async {
    let log = ModelLog()
    let host = UIHostingController(rootView: FoldProbe(log: log))
    let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 951, height: 669))
    window.rootViewController = host
    window.isHidden = false
    for width in [UIUserInterfaceSizeClass.compact, .regular, .compact, .regular] {
      host.traitOverrides.horizontalSizeClass = width
      let expected: UserInterfaceSizeClass = width == .regular ? .regular : .compact
      let reached = await eventually { log.sizeClass == expected && log.created > 0 }
      XCTAssertTrue(reached)
    }
    XCTAssertEqual(log.created, 1)
    window.isHidden = true
  }
}

private final class ModelLog {
  var created = 0
  var sizeClass: UserInterfaceSizeClass?
}

private struct FoldProbe: View {
  let log: ModelLog
  @Environment(\.horizontalSizeClass) private var sizeClass
  @State private var path: [ScreenRoute] = [.agent(AgentRoute(slug: "analyst", name: "Analyst"))]

  var body: some View {
    ListDetailView(path: $path, firstRow: nil, emptyText: "", emptySymbol: "bell") {
      List { Text("row") }
    } detail: { _ in
      FoldProbeScreen(log: log)
    }
    .onChange(of: sizeClass, initial: true) { _, size in log.sizeClass = size }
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

private actor SlowAgentList: AgentListBackend {
  private var waiting: [CheckedContinuation<[AgentSummary], Never>] = []

  func agents() async throws -> [AgentSummary] {
    await withCheckedContinuation { waiting.append($0) }
  }

  func agentConversations() async throws -> [AgentConversationRow] {
    [
      AgentConversationRow.decode(
        .object([
          "agent_id": .string("a1"), "agent_slug": .string("analyst"), "session_id": .string("s1"),
          "agent_post_seq": .number(5), "read_seq": .number(1),
        ]))!
    ]
  }

  func waitingCount() -> Int { waiting.count }

  func answer(_ index: Int, name: String) {
    waiting[index].resume(returning: [
      AgentSummary(id: "a1", slug: "analyst", name: name, role: nil, initials: "A", isDefault: true, mine: true)
    ])
  }
}

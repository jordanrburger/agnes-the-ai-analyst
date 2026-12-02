import AgnesCore
import Observation
import SwiftUI
import XCTest

@testable import AgnesPhone

final class ListDetailTests: XCTestCase {
  @MainActor
  private func openPanel(_ path: [CommentRoute], in container: CommentsContainer = .column) -> CommentsPanel {
    let panel = CommentsPanel()
    panel.move(to: container)
    panel.open(path)
    return panel
  }

  @MainActor
  func testFoldingKeepsTheOpenCommentAndFilterAndNeverShowsTwoContainers() {
    let panel = openPanel([.thread("t1")])
    panel.status = .addressed
    XCTAssertTrue(panel.showsColumn)
    XCTAssertFalse(panel.showsSheet)
    panel.move(to: .sheet)
    XCTAssertTrue(panel.showsSheet)
    XCTAssertFalse(panel.showsColumn)
    panel.sheetAppeared()
    panel.setPath([], from: .column)
    XCTAssertEqual(panel.path, [.thread("t1")])
    panel.move(to: .column)
    XCTAssertFalse(panel.showsSheet)
    XCTAssertFalse(panel.showsColumn)
    panel.setPath([], from: .sheet)
    panel.sheetDismissed()
    XCTAssertTrue(panel.showsColumn)
    XCTAssertEqual(panel.path, [.thread("t1")])
    XCTAssertEqual(panel.status, .addressed)
  }

  @MainActor
  func testTheColumnWaitsForASheetThatWasAskedForAndForOneThatIsStillLeaving() async {
    let panel = CommentsPanel(sheetGrace: .milliseconds(20))
    panel.open([.thread("t1")])
    panel.move(to: .column)
    XCTAssertFalse(panel.showsColumn)
    panel.sheetAppeared()
    XCTAssertFalse(panel.showsColumn)
    panel.move(to: .sheet)
    panel.sheetDismissed()
    panel.move(to: .column)
    XCTAssertFalse(panel.showsColumn)
    panel.sheetAppeared()
    try? await Task.sleep(for: .milliseconds(60))
    XCTAssertFalse(panel.showsColumn)
    panel.sheetDismissed()
    XCTAssertTrue(panel.showsColumn)

    let never = CommentsPanel(sheetGrace: .milliseconds(20))
    never.open()
    never.move(to: .column)
    let shown = await eventually { never.showsColumn }
    XCTAssertTrue(shown)
    never.sheetAppeared()
    XCTAssertFalse(never.showsColumn)
  }

  @MainActor
  func testALatePhraseAnswerNeverReplacesWhatWasOpenedMeanwhileButSurvivesAFold() {
    let selection = PassageSelection(anchor: PassageAnchor(exact: "one"))
    let panel = openPanel([])
    let old = panel.turn
    panel.close()
    panel.open()
    panel.setPath([.compose], from: .column)
    panel.found(selection, turn: old)
    XCTAssertEqual(panel.path, [.compose])
    let current = panel.turn
    panel.move(to: .sheet)
    panel.found(selection, turn: current)
    XCTAssertEqual(panel.path, [.passage(selection)])
  }

  @MainActor
  func testASentCommentLeavesItsOwnComposerInAnyContainerAndNoOther() {
    let one = PassageAnchor(exact: "one")
    let panel = openPanel([.compose], in: .sheet)
    panel.status = .addressed
    panel.sheetAppeared()
    panel.move(to: .column)
    panel.sent(one)
    XCTAssertEqual(panel.path, [.compose])
    panel.sent(nil)
    XCTAssertEqual(panel.path, [])
    XCTAssertEqual(panel.status, .open)
    panel.open([.passage(PassageSelection(anchor: one, threadIDs: ["t1"]))])
    panel.sent(nil)
    XCTAssertEqual(panel.path.count, 1)
    panel.sent(one)
    XCTAssertEqual(panel.path, [])
    panel.open([.thread("t1")])
    panel.sent(nil)
    XCTAssertEqual(panel.path, [.thread("t1")])
  }

  @MainActor
  func testAnUnfinishedPhraseSurvivesAFoldAndALinkQuestionEndsWithIt() throws {
    let panel = openPanel([])
    panel.askingPhrase = true
    panel.phrase = "monthly revenue"
    panel.link = try XCTUnwrap(URL(string: "https://example.com"))
    panel.refusal = "busy"
    panel.move(to: .sheet)
    XCTAssertNil(panel.link)
    panel.move(to: .column)
    XCTAssertTrue(panel.askingPhrase)
    XCTAssertEqual(panel.phrase, "monthly revenue")
    panel.link = try XCTUnwrap(URL(string: "https://example.com"))
    XCTAssertNotNil(panel.refusal)
    XCTAssertTrue(panel.notFound("missing", turn: panel.turn))
    panel.move(to: .sheet)
    XCTAssertEqual(panel.phraseMessage, "missing")
    panel.link = URL(string: "https://example.com")
    let old = panel.turn
    panel.setPath([.thread("t1")], from: .sheet)
    XCTAssertFalse(panel.askingPhrase)
    XCTAssertNil(panel.link)
    XCTAssertNil(panel.refusal)
    XCTAssertEqual(panel.phrase, "monthly revenue")
    XCTAssertFalse(panel.notFound("late", turn: old))
    panel.close()
    XCTAssertEqual(panel.phrase, "")
    XCTAssertNil(panel.phraseMessage)
    let replaced = openPanel([])
    replaced.askingPhrase = true
    replaced.phrase = "monthly"
    replaced.documentReplaced()
    XCTAssertFalse(replaced.askingPhrase)
    XCTAssertEqual(replaced.phrase, "")
  }

  @MainActor
  func testAnUnfinishedStatusNoteSurvivesAFoldAndIsDroppedWithItsThread() {
    let model = ArtifactCommentsModel(
      target: Make.target(), backend: FakeComments(Make.listing()), drafts: nil, onUnauthorized: {})
    let panel = openPanel([.thread("t1")])
    panel.model = model
    model.asking = CommentAsk(threadID: "t1", action: .dismiss)
    model.askNote = "Superseded"
    panel.move(to: .sheet)
    panel.move(to: .column)
    XCTAssertEqual(model.asking?.action, .dismiss)
    XCTAssertEqual(model.askNote, "Superseded")
    panel.open([.thread("t2")])
    XCTAssertNil(model.asking)
    model.asking = CommentAsk(threadID: "t2", action: .dismiss)
    panel.close()
    XCTAssertNil(model.asking)
  }

  @MainActor
  func testBesideTheDocumentAnotherPassageOrMarkTakesThePanelButNotTheSheet() {
    let column = openPanel([.passage(PassageSelection(anchor: PassageAnchor(exact: "one")))])
    let next = CommentRoute.passage(PassageSelection(anchor: PassageAnchor(exact: "two")))
    column.open([next])
    XCTAssertEqual(column.path, [next])
    column.open([.thread("t1")])
    XCTAssertEqual(column.path, [.thread("t1")])
    let sheet = openPanel([.compose], in: .sheet)
    sheet.open([.thread("t1")])
    XCTAssertEqual(sheet.path, [.compose])
    sheet.close()
    sheet.status = .dismissed
    sheet.open()
    XCTAssertEqual(sheet.status, .open)
  }

  @MainActor
  func testAPageSwitchMovesThePanelToTheListAndClosesTheSheet() {
    let column = openPanel([.thread("t1")])
    column.status = .addressed
    column.documentReplaced()
    XCTAssertTrue(column.showsColumn)
    XCTAssertEqual(column.path, [])
    XCTAssertEqual(column.status, .open)
    let sheet = openPanel([.thread("t1")], in: .sheet)
    sheet.documentReplaced()
    XCTAssertFalse(sheet.isOpen)
  }

  @MainActor
  func testTheColumnShowsOnlyThePanelOfTheArtifactOnTopAndClosesItWhenThatChanges() {
    let artifact = ArtifactRoute(id: "a1", title: "Plan")
    let other = ArtifactRoute(id: "a2", title: "Other")
    for next in [[ScreenRoute](), [.artifact(other)], [.artifact(artifact), .artifact(other)]] {
      let column = CommentsColumn()
      column.pathChanged([.artifact(artifact)])
      let panel = openPanel([])
      column.claim(panel, route: artifact)
      XCTAssertTrue(column.shown === panel)
      column.pathChanged([.artifact(artifact)])
      XCTAssertTrue(column.shown === panel)
      column.pathChanged(next)
      XCTAssertNil(column.shown)
      XCTAssertFalse(panel.isOpen)
    }
    let column = CommentsColumn()
    column.pathChanged([.artifact(other)])
    let late = openPanel([])
    column.claim(late, route: artifact)
    XCTAssertNil(column.shown)
    XCTAssertFalse(late.isOpen)
    let done = openPanel([])
    column.claim(done, route: other)
    done.close()
    XCTAssertNil(column.shown)
  }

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
      ColumnSplit(vertical: true, listLength: 455, gap: 40))
  }

  func testAHorizontalHingeLeavesTheReaderAboveTheListBelowAndNothingOverIt() {
    let hinge = CGRect(x: 0, y: 456, width: 669, height: 40)
    let bounds = CGRect(x: 0, y: 0, width: 669, height: 951)
    let halfOpen = ColumnSplit.make(size: bounds.size, divisions: [hinge]).frames(in: bounds)
    XCTAssertEqual(halfOpen.gap, hinge)
    XCTAssertEqual(halfOpen.detail, CGRect(x: 0, y: 0, width: 669, height: 456))
    XCTAssertEqual(halfOpen.list, CGRect(x: 0, y: 496, width: 669, height: 455))
    let open = CGRect(x: 0, y: 0, width: 951, height: 669)
    let book = ColumnSplit.make(size: open.size, divisions: [CGRect(x: 456, y: 0, width: 40, height: 669)]).frames(in: open)
    XCTAssertEqual(book.list.maxX, 456)
    XCTAssertEqual(book.detail.minX, 496)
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
  func testAFocusedCardStopsFollowingUntilTheBottomOrASend() {
    guard #available(iOS 18.0, *) else { return }
    let place = TranscriptPlace()
    place.record(atBottom: true, height: 400)
    place.focus("card")
    place.record(atBottom: false, height: 400)
    place.record(atBottom: false, height: 200)
    XCTAssertFalse(place.follows)
    XCTAssertEqual(place.focused, "card")

    place.record(atBottom: true, height: 200)
    XCTAssertTrue(place.follows)

    place.focus("card")
    place.followBottom()
    XCTAssertTrue(place.follows)

    place.focus("card")
    place.userScroll(true)
    place.userScroll(false)
    XCTAssertNil(place.focused)
    XCTAssertFalse(place.follows)
    place.record(atBottom: true, height: 400)
    XCTAssertTrue(place.follows)
  }

  @MainActor
  func testAFocusedCardScrolledOutOfViewIsNotBroughtBack() {
    let place = TranscriptPlace()
    place.record(atBottom: false, height: 400)
    place.focus("card")
    XCTAssertNil(place.visibleFocus)
    place.record("card", CGRect(x: 0, y: 300, width: 300, height: 90))
    XCTAssertEqual(place.visibleFocus, "card")
    place.record("card", CGRect(x: 0, y: 450, width: 300, height: 90))
    XCTAssertNil(place.visibleFocus)
    place.record("card", CGRect(x: 0, y: -100, width: 300, height: 90))
    XCTAssertNil(place.visibleFocus)
    place.record("card", nil)
    XCTAssertNil(place.visibleFocus)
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
  func testOpenScreenSurvivesWidthChanges() async throws {
    func activeScene() -> UIWindowScene? {
      UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        .first { $0.activationState == .foregroundActive }
    }
    _ = await eventually { activeScene() != nil }
    let scene = try XCTUnwrap(activeScene())
    let log = FoldLog()
    let width = FoldWidth()
    let window = UIWindow(windowScene: scene)
    window.rootViewController = UIHostingController(rootView: FoldProbe(log: log, width: width))
    window.isHidden = false
    for sizeClass in [UserInterfaceSizeClass.compact, .regular, .compact, .regular] {
      width.sizeClass = sizeClass
      let rendered = await eventually {
        log.screen == sizeClass && log.listsShown == (sizeClass == .regular ? 1 : 0)
      }
      XCTAssertTrue(rendered)
    }
    XCTAssertEqual(log.created, 1)
    window.isHidden = true
    window.rootViewController = nil
  }
}

@MainActor
@Observable
private final class FoldWidth {
  var sizeClass: UserInterfaceSizeClass = .compact
}

@MainActor
private final class FoldLog {
  var created = 0
  var screen: UserInterfaceSizeClass?
  var listsShown = 0
}

private struct FoldProbe: View {
  let log: FoldLog
  let width: FoldWidth
  @State private var path: [ScreenRoute] = [.agent(AgentRoute(slug: "analyst", name: "Analyst"))]

  var body: some View {
    ListDetailView(path: $path, firstRow: nil, emptyText: "", emptySymbol: "bell") {
      List {
        Text("row")
          .onAppear { log.listsShown += 1 }
          .onDisappear { log.listsShown -= 1 }
      }
    } detail: { _ in
      FoldProbeScreen(log: log)
    }
    .environment(\.horizontalSizeClass, width.sizeClass)
  }
}

private struct FoldProbeScreen: View {
  let log: FoldLog
  @Environment(\.horizontalSizeClass) private var sizeClass
  @State private var made = false

  var body: some View {
    Text("screen")
      .onAppear {
        guard !made else { return }
        made = true
        log.created += 1
      }
      .onChange(of: sizeClass, initial: true) { _, size in log.screen = size }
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

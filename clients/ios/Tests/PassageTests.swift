import AgnesCore
import WebKit
import XCTest

@testable import AgnesPhone

@MainActor
final class FakePassageScript: PassageScripting {
  var read: Any?
  var answers: [String: Any] = [:]
  var during: (String) -> Void = { _ in }
  private(set) var calls: [(body: String, arguments: [String: Any])] = []

  static func snapshot(
    _ text: String, _ start: Int = -1, _ end: Int = -1, selected: String = "", over: Bool = false
  ) -> [String: Any] {
    [
      "text": text, "start": NSNumber(value: start), "end": NSNumber(value: end), "selected": selected,
      "over": NSNumber(value: over),
    ]
  }

  func call(_ body: String, _ arguments: [String: Any]) async -> Any? {
    calls.append((body, arguments))
    during(body)
    return body == PassageScript.read ? read : answers[body]
  }
}

@MainActor
final class PassageTests: XCTestCase {
  private let text = "Intro.\n  Costs rise by 11%\n   of signups. Costs fall. Costs rise again."

  private func offsets(_ needle: String, in text: String) -> Range<Int> {
    let range = (text as NSString).range(of: needle)
    return range.location..<(range.location + range.length)
  }

  private func marked(_ script: FakePassageScript, _ marks: [PassageMark]) async -> PassageReader {
    let reader = PassageReader(markDelays: [.zero])
    reader.attach(script)
    script.answers[PassageScript.mark] = NSNumber(value: true)
    await reader.mark(marks)
    return reader
  }

  func testAnAnchorIsTheTrimmedQuoteWithThirtyTwoUnitsAroundItAsOnTheWeb() {
    let document = PassageText(text)
    let range = offsets("  Costs rise by 11%\n", in: text)
    let anchor = document.quoted(start: range.lowerBound, end: range.upperBound, selected: "")?.anchor
    XCTAssertEqual(anchor?.exact, "Costs rise by 11%")
    XCTAssertEqual(anchor?.prefix, "Intro.\n  ")
    XCTAssertEqual(anchor?.suffix, "\n   of signups. Costs fall. Cost")
    XCTAssertEqual(anchor?.suffix.utf16.count, 32)
    XCTAssertNil(document.quoted(start: 6, end: 9, selected: ""))
    XCTAssertNil(document.quoted(start: -1, end: -1, selected: " \u{A0}\n"))
  }

  func testAQuoteIsCappedAndNeverCutsACharacterInHalf() {
    let long = String(repeating: "a", count: 1_999) + "\u{1F600}" + String(repeating: "b", count: 40)
    let anchor = PassageText(long).quoted(start: 0, end: long.utf16.count, selected: "")?.anchor
    XCTAssertEqual(anchor?.exact, String(repeating: "a", count: 1_999))
    XCTAssertEqual(anchor?.suffix, "\u{1F600}" + String(repeating: "b", count: 30))
    XCTAssertEqual(PassageText("\u{1F600}x").quoted(start: 1, end: 3, selected: "")?.anchor.exact, "x")
    let before = "\u{1F600}" + String(repeating: "c", count: 31) + "x"
    XCTAssertEqual(PassageText(before).quoted(33..<34)?.anchor.prefix, String(repeating: "c", count: 31))
  }

  func testASelectionWithoutOffsetsIsFoundByItsTextIgnoringCaseAndSpacing() {
    let document = PassageText(text)
    XCTAssertEqual(document.quoted(start: -1, end: -1, selected: "Costs fall")?.anchor.suffix, ". Costs rise again.")
    XCTAssertEqual(
      document.quoted(start: -1, end: -1, selected: "COSTS RISE BY 11% OF")?.anchor.exact, "Costs rise by 11%\n   of")
    XCTAssertEqual(document.quoted(start: -1, end: -1, selected: "not here")?.anchor, PassageAnchor(exact: "not here"))
  }

  func testAQuoteIsPlacedOnlyWhenItsPlaceIsCertain() {
    let document = PassageText(text)
    XCTAssertEqual(
      document.locate(PassageAnchor(exact: "Costs rise by 11% of signups")),
      .found(offsets("Costs rise by 11%\n   of signups", in: text)))
    XCTAssertEqual(document.locate(PassageAnchor(exact: "Costs rise")), .ambiguous)
    let last = text.utf16.count - 17
    XCTAssertEqual(
      document.locate(PassageAnchor(exact: "Costs rise", suffix: " again.")), .found(last..<(last + 10)))
    XCTAssertEqual(document.locate(PassageAnchor(exact: "gone")), .missing)
    XCTAssertEqual(document.locate(PassageAnchor(exact: " ")), .missing)
  }

  private func find(_ phrase: String, in text: String, hidden: Set<Int> = []) -> PassagePlace {
    let tiers = PassageText(text).matches(phrase)
    let visible = Set(tiers.joined().filter { !hidden.contains($0.lowerBound) })
    return PassageText.choose(tiers, visible: visible)
  }

  func testAPhraseIsFoundByTheClosestKindOfMatchAndOnlyThenLoosely() {
    let apart = "Keep a part for later. Store the rest apart. A  Part two"
    XCTAssertEqual(find("a part", in: apart), .found(5..<11))
    XCTAssertEqual(find("A Part", in: apart), .found(45..<52))
    XCTAssertEqual(find("KEEP A PART", in: apart), .found(0..<11))
    XCTAssertEqual(find("A PART", in: "Keep a part. Rest apart."), .found(5..<11))
    XCTAssertEqual(find("ap art", in: "Store the rest apart."), .found(15..<20))
    XCTAssertEqual(find("costs  FALL", in: text), .found(offsets("Costs fall", in: text)))
    XCTAssertEqual(find("Costs", in: text), .ambiguous)
    XCTAssertEqual(find("", in: text), .missing)
    XCTAssertEqual(find("x", in: String(repeating: "x ", count: PassageLimits.phraseMatches + 1)), .ambiguous)
  }

  func testAPhrasePrefersItsOnlyVisibleCopyAndAHiddenOneIsUsedOnlyWhenNothingVisibleMatches() {
    let both = "Use BigQuery now. Pouzij BigQuery ted."
    XCTAssertEqual(find("BigQuery", in: both), .ambiguous)
    XCTAssertEqual(find("BigQuery", in: both, hidden: [25]), .found(4..<12))
    XCTAssertEqual(find("BigQuery", in: both, hidden: [4]), .found(25..<33))
    XCTAssertEqual(find("BigQuery", in: both, hidden: [4, 25]), .ambiguous)
    XCTAssertEqual(find("BigQuery now", in: both, hidden: [4]), .found(4..<16))
    XCTAssertEqual(find("bigquery", in: "BigQuery bigquery", hidden: [9]), .found(0..<8))
  }

  func testAPhraseVisibleOnceInABilingualPageIsQuotedFromTheVisibleCopy() async throws {
    let (view, script) = await page(
      """
      <!doctype html><body><div lang=cs style="display:none">Pouzij BigQuery ted</div>
      <div lang=en>Use BigQuery now</div><p style="visibility:hidden">Not BigQuery</p></body>
      """)
    let reader = PassageReader(markDelays: [.zero])
    reader.attach(script)
    guard case .success(let selection) = await reader.find("BigQuery") else { return XCTFail("not found") }
    XCTAssertTrue(selection.anchor.prefix.hasSuffix("Use "))
    XCTAssertTrue(selection.anchor.suffix.hasPrefix(" now"))
    script.remove(from: view)
  }

  func testAPhraseIsRefusedWhenThePageChangedBeforeItsVisibilityWasRead() async {
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(text)
    script.answers[PassageScript.visible] = NSNull()
    let reader = await marked(script, [])
    let found = await reader.find("Costs fall")
    XCTAssertEqual(found, .failure(.unreadable))
  }

  func testOneLanguageOfABilingualDocumentIsToldFromTheOther() {
    let both = "Plan 2027: yes. Pl\u{E1}n 2027: ano."
    let document = PassageText(both)
    XCTAssertEqual(document.locate(PassageAnchor(exact: "2027")), .ambiguous)
    XCTAssertEqual(
      document.locate(PassageAnchor(exact: "2027", prefix: "Pl\u{E1}n ", suffix: ": ano.")), .found(21..<25))
  }

  func testAHostileDocumentOfRepeatsIsSearchedInLinearTime() {
    let hay = PassageText(String(repeating: "a", count: 200_000))
    XCTAssertEqual(hay.locate(PassageAnchor(exact: String(repeating: "a", count: 1_999) + "b")), .missing)
    XCTAssertEqual(hay.locate(PassageAnchor(exact: "a")), .ambiguous)
  }

  func testAnythingButTheExpectedShapeFromThePageIsRefused() {
    XCTAssertNotNil(PassageSnapshot.decode(FakePassageScript.snapshot("abc", 0, 3)))
    XCTAssertNil(PassageSnapshot.decode(FakePassageScript.snapshot("abc", 0, 4)))
    XCTAssertNil(PassageSnapshot.decode(FakePassageScript.snapshot("abc", -2, 1)))
    let starts: [Any] = [NSNumber(value: true), NSNumber(value: Double.nan), NSNumber(value: 0.5), "0", NSNull()]
    for start in starts {
      var bad = FakePassageScript.snapshot("abc", 0, 1)
      bad["start"] = start
      XCTAssertNil(PassageSnapshot.decode(bad))
    }
    var bad = FakePassageScript.snapshot("abc", 0, 1)
    bad["over"] = NSNumber(value: 1)
    XCTAssertNil(PassageSnapshot.decode(bad))
    let huge = String(repeating: "a", count: PassageLimits.text + 1)
    XCTAssertNil(PassageSnapshot.decode(FakePassageScript.snapshot(huge)))
    let selected = String(repeating: "a", count: PassageLimits.selected + 1)
    XCTAssertNil(PassageSnapshot.decode(FakePassageScript.snapshot("a", selected: selected)))
    XCTAssertNil(PassageSnapshot.decode(NSNull()))
    XCTAssertNil(PassageValue.bool(NSNumber(value: 1)))
    XCTAssertEqual(PassageValue.indexes([NSNumber(value: 0), NSNumber(value: 1)], below: 2), [0, 1])
    let lists: [Any] = [[NSNumber(value: 2)], [NSNumber(value: -1)], [NSNumber(value: true)], ["0"], "0", NSNull()]
    for list in lists { XCTAssertEqual(PassageValue.indexes(list, below: 2), []) }
  }

  func testOnlyNumbersAreHandedToTheScriptWhenThreadsAreMarked() async {
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(text)
    let reader = await marked(
      script,
      [
        PassageMark(id: "t1", anchor: PassageAnchor(exact: "Costs fall"), open: true),
        PassageMark(id: "t2", anchor: PassageAnchor(exact: "Intro"), open: false),
        PassageMark(id: "t3", anchor: PassageAnchor(exact: "Costs rise"), open: true),
        PassageMark(id: "t4", anchor: PassageAnchor(exact: "gone"), open: true),
      ])
    let mark = script.calls.last { $0.body == PassageScript.mark }
    let range = offsets("Costs fall", in: text)
    XCTAssertEqual(mark?.arguments["offsets"] as? [Int], [range.lowerBound, range.upperBound])
    XCTAssertEqual(mark?.arguments.keys.sorted(), ["offsets", "token", "waiting"])
    XCTAssertEqual(reader.places["t2"], .found(0..<5))
    XCTAssertEqual(reader.places["t3"], .ambiguous)
    XCTAssertEqual(reader.places["t4"], .missing)
  }

  func testAWaitingCommentIsMarkedApartByNumbersOnlyAndIsNoThreadOfASelection() async {
    let script = FakePassageScript()
    let range = offsets("Costs fall", in: text)
    script.read = FakePassageScript.snapshot(text, range.lowerBound, range.upperBound)
    let reader = await marked(
      script,
      [
        PassageMark(id: "t1", anchor: PassageAnchor(exact: "Intro"), open: true),
        PassageMark(id: "waiting/x", anchor: PassageAnchor(exact: "Costs fall"), open: true, isWaiting: true),
        PassageMark(id: "waiting/y", anchor: PassageAnchor(exact: "Costs rise"), open: true, isWaiting: true),
      ])
    let mark = script.calls.last { $0.body == PassageScript.mark }
    XCTAssertEqual(mark?.arguments["offsets"] as? [Int], [range.lowerBound, range.upperBound, 0, 5])
    XCTAssertEqual(mark?.arguments["waiting"] as? Int, 1)
    script.answers[PassageScript.hit] = [NSNumber(value: 0)]
    let hit = await reader.thread(at: .zero)
    XCTAssertEqual(hit, "waiting/x")
    guard case .passage(let selection) = await reader.capture() else { return XCTFail("no passage") }
    XCTAssertEqual(selection.threadIDs, [])
  }

  func testATapOpensTheShortestPassageUnderItAndNothingForAForgedAnswer() async {
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(text)
    let reader = await marked(
      script,
      [
        PassageMark(id: "wide", anchor: PassageAnchor(exact: "of signups. Costs fall."), open: true),
        PassageMark(id: "narrow", anchor: PassageAnchor(exact: "Costs fall"), open: true),
      ])
    script.answers[PassageScript.hit] = [NSNumber(value: 0), NSNumber(value: 1)]
    let shortest = await reader.thread(at: .zero)
    XCTAssertEqual(shortest, "narrow")
    script.answers[PassageScript.hit] = [NSNumber(value: 7)]
    let forged = await reader.thread(at: .zero)
    XCTAssertNil(forged)
    script.answers[PassageScript.hit] = [NSNumber]()
    let beside = await reader.thread(at: .zero)
    XCTAssertNil(beside)
    script.answers[PassageScript.hit] = [NSNumber(value: 0)]
    script.answers[PassageScript.selecting] = NSNumber(value: true)
    await reader.selectionChanged(from: script)
    let selecting = await reader.thread(at: .zero)
    XCTAssertNil(selecting)
  }

  func testAPageThatChangesWhileItIsReadIsNeitherMarkedNorTappable() async {
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(text)
    script.answers[PassageScript.mark] = NSNumber(value: false)
    script.answers[PassageScript.hit] = [NSNumber(value: 0)]
    let reader = PassageReader(markDelays: [.zero, .zero])
    reader.attach(script)
    await reader.mark([PassageMark(id: "t1", anchor: PassageAnchor(exact: "Costs fall"), open: true)])
    XCTAssertEqual(script.calls.filter { $0.body == PassageScript.mark }.count, 2)
    XCTAssertEqual(reader.places, [:])
    let hit = await reader.thread(at: .zero)
    XCTAssertNil(hit)
  }

  func testNothingReadFromAnEarlierDocumentActsOnTheNextOne() async {
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(text, 0, 5, selected: "Intro")
    let mark = PassageMark(id: "t1", anchor: PassageAnchor(exact: "Costs fall"), open: true)
    let reader = await marked(script, [mark])
    script.answers[PassageScript.hit] = [NSNumber(value: 0)]
    script.answers[PassageScript.reveal] = NSNumber(value: true)

    script.during = { if $0 == PassageScript.read { reader.documentChanged() } }
    let captured = await reader.capture()
    XCTAssertNil(captured)
    await reader.mark([mark])
    XCTAssertEqual(reader.places, [:])

    script.during = { _ in }
    await reader.mark([mark])
    script.during = { if $0 == PassageScript.hit { reader.documentChanged() } }
    let hit = await reader.thread(at: .zero)
    XCTAssertNil(hit)

    script.during = { _ in }
    await reader.mark([mark])
    script.during = { if $0 == PassageScript.reveal { reader.documentChanged() } }
    let shown = await reader.reveal("t1")
    XCTAssertFalse(shown)
    let again = await reader.reveal("t1")
    XCTAssertFalse(again)

    script.during = { _ in }
    await reader.selectionChanged(from: FakePassageScript())
    XCTAssertFalse(reader.hasSelection)
    XCTAssertEqual(script.calls.filter { $0.body == PassageScript.selecting }.count, 0)
    script.answers[PassageScript.selecting] = NSNumber(value: false)
    await reader.selectionChanged(from: script)
    XCTAssertFalse(reader.hasSelection)
    script.answers[PassageScript.selecting] = NSNumber(value: true)
    script.during = { if $0 == PassageScript.selecting { reader.documentChanged() } }
    await reader.selectionChanged(from: script)
    XCTAssertFalse(reader.hasSelection)
    script.during = { _ in }
    await reader.selectionChanged(from: script)
    XCTAssertTrue(reader.hasSelection)
    reader.documentChanged()
    XCTAssertFalse(reader.hasSelection)
    let tokens = script.calls.filter { $0.body == PassageScript.read }.compactMap { $0.arguments["token"] as? Int }
    XCTAssertEqual(Set(tokens).count, tokens.count)
  }

  func testASelectionNamesTheOpenThreadsItOverlapsAndATooLongDocumentOnlyGivesItsQuote() async {
    let script = FakePassageScript()
    let range = offsets("fall. Costs", in: text)
    script.read = FakePassageScript.snapshot(text, range.lowerBound, range.upperBound)
    let reader = await marked(
      script,
      [
        PassageMark(id: "t1", anchor: PassageAnchor(exact: "Costs fall"), open: true),
        PassageMark(id: "t2", anchor: PassageAnchor(exact: "Intro"), open: true),
        PassageMark(id: "t3", anchor: PassageAnchor(exact: "of signups. Costs fall"), open: false),
      ])
    guard case .passage(let selection) = await reader.capture() else { return XCTFail("no passage") }
    XCTAssertEqual(selection.anchor.exact, "fall. Costs")
    XCTAssertEqual(selection.threadIDs, ["t1"])
    script.read = FakePassageScript.snapshot("", selected: " a quote ", over: true)
    let long = await reader.capture()
    XCTAssertEqual(long, .text("a quote"))
    script.read = FakePassageScript.snapshot(text)
    let nothing = await reader.capture()
    XCTAssertNil(nothing)
  }

  func testOverlapIsCountedOnTheQuoteThatIsShownNotOnTheWholeSelection() async {
    let long = String(repeating: "a ", count: 1_250) + "far thread " + String(repeating: "b ", count: 300)
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(long, 0, long.utf16.count)
    let reader = await marked(script, [PassageMark(id: "far", anchor: PassageAnchor(exact: "far thread"), open: true)])
    guard case .passage(let selection) = await reader.capture() else { return XCTFail("no passage") }
    XCTAssertLessThanOrEqual(selection.anchor.exact.utf16.count, PassageLimits.exact)
    XCTAssertEqual(selection.threadIDs, [])
  }

  func testNothingIsReadWhenThereIsNothingToMarkAndAClearedListIsUnmarkedWithoutAFullRead() async {
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(text)
    let reader = await marked(script, [])
    XCTAssertEqual(script.calls.count, 0)
    await reader.mark([PassageMark(id: "t1", anchor: PassageAnchor(exact: "Costs fall"), open: true)])
    let before = script.calls.count
    await reader.mark([])
    XCTAssertEqual(script.calls.dropFirst(before).map(\.body), [PassageScript.clear])
    XCTAssertEqual(reader.places, [:])
    await reader.mark([])
    XCTAssertEqual(script.calls.count, before + 1)
  }

  func testAPostedPassageClearsItsOwnSelectionOnly() async {
    let script = FakePassageScript()
    let range = offsets("Costs fall", in: text)
    script.read = FakePassageScript.snapshot(text, range.lowerBound, range.upperBound)
    script.answers[PassageScript.selecting] = NSNumber(value: true)
    let reader = await marked(script, [])
    await reader.selectionChanged(from: script)
    await reader.deselect(PassageAnchor(exact: "Intro."))
    XCTAssertTrue(reader.hasSelection)
    guard case .passage(let selection) = await reader.capture() else { return XCTFail("no passage") }
    await reader.deselect(selection.anchor)
    XCTAssertFalse(reader.hasSelection)
    XCTAssertEqual(script.calls.filter { $0.body == PassageScript.deselect }.count, 1)
  }

  func testAPassageHiddenNowIsReportedAsNotShown() async {
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(text)
    let reader = await marked(script, [PassageMark(id: "t1", anchor: PassageAnchor(exact: "Costs fall"), open: true)])
    script.answers[PassageScript.reveal] = NSNumber(value: false)
    let shown = await reader.reveal("t1")
    XCTAssertFalse(shown)
    XCTAssertNotNil(reader.places["t1"]?.range)
  }

  func testShowInTextFindsAThreadBeyondTheHighlightLimit() async throws {
    let script = FakePassageScript()
    script.read = FakePassageScript.snapshot(text)
    let crowd = (0..<PassageLimits.marks).map {
      PassageMark(id: "o\($0)", anchor: PassageAnchor(exact: "Intro."), open: true)
    }
    let addressed = PassageMark(id: "t1", anchor: PassageAnchor(exact: "Costs fall"), open: false)
    let reader = await marked(script, crowd + [addressed])
    script.answers[PassageScript.reveal] = NSNumber(value: true)
    let unknown = await reader.reveal("t1")
    XCTAssertFalse(unknown)
    let shown = await reader.reveal("t1", anchor: PassageAnchor(exact: "Costs fall"))
    XCTAssertTrue(shown)
    let call = try XCTUnwrap(script.calls.last { $0.body == PassageScript.reveal })
    let range = offsets("Costs fall", in: text)
    XCTAssertEqual(call.arguments["start"] as? Int, range.lowerBound)
    XCTAssertEqual(call.arguments["end"] as? Int, range.upperBound)
  }

  private func page(_ html: String) async -> (WKWebView, WebPassageScript) {
    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .nonPersistent()
    let script = WebPassageScript()
    script.install(in: configuration)
    let view = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 700), configuration: configuration)
    script.attach(view)
    let loaded = LoadWaiter()
    view.navigationDelegate = loaded
    view.loadHTMLString(html, baseURL: URL(string: "https://artifacts.example.com/"))
    await loaded.wait()
    return (view, script)
  }

  func testThePageWorldSeesNoHandlerOrNameAndItsOverridesAndClobberingChangeNothing() async throws {
    let (view, script) = await page(
      """
      <!doctype html><body><p id=p>Costs fall in spring.</p><style>.x{}</style>
      <div data-agnes-chrome>chrome</div><img name=body><form id=passages><input name=parentNode></form>
      <script>
      window.getSelection = () => ({ rangeCount: 1, isCollapsed: false, toString: () => 'forged' });
      Document.prototype.getSelection = window.getSelection;
      Document.prototype.createTreeWalker = () => { throw new Error('no'); };
      </script></body>
      """)
    let seen = try await view.callAsyncJavaScript(
      """
      const bridge = window.webkit && window.webkit.messageHandlers;
      return [typeof (bridge && bridge.selection), typeof (window.passages && window.passages.read)];
      """, arguments: [:], in: nil, contentWorld: .page)
    XCTAssertEqual(seen as? [String], ["undefined", "undefined"])
    let read = PassageSnapshot.decode(await script.call(PassageScript.read, ["token": 1, "slot": 1]))
    let shown = try XCTUnwrap(read)
    XCTAssertTrue(shown.text.contains("Costs fall in spring."))
    XCTAssertTrue(shown.text.contains("chrome"))
    XCTAssertFalse(shown.text.contains("forged"))
    XCTAssertEqual(shown.selected, "")
    let before = try await view.evaluateJavaScript("document.documentElement.outerHTML") as? String
    let range = offsets("fall", in: shown.text)
    let numbers = [range.lowerBound, range.upperBound]
    let marked = await script.call(PassageScript.mark, ["token": 1, "offsets": numbers, "waiting": 0])
    XCTAssertEqual(PassageValue.bool(marked), true)
    let after = try await view.evaluateJavaScript("document.documentElement.outerHTML") as? String
    XCTAssertEqual(before, after)
    _ = await script.call(PassageScript.read, ["token": 5, "slot": 0])
    _ = await script.call(PassageScript.read, ["token": 6, "slot": 2])
    let overlapped = await script.call(PassageScript.mark, ["token": 1, "offsets": numbers, "waiting": 0])
    XCTAssertEqual(PassageValue.bool(overlapped), true)
    let foreign = await script.call(PassageScript.mark, ["token": 2, "offsets": numbers, "waiting": 0])
    XCTAssertEqual(PassageValue.bool(foreign), false)
    _ = try await view.evaluateJavaScript("document.getElementById('p').firstChild.data = 'Other'; 1")
    let changed = await script.call(PassageScript.mark, ["token": 1, "offsets": numbers, "waiting": 0])
    XCTAssertEqual(PassageValue.bool(changed), false)
    script.remove(from: view)
  }

  func testALinkUnderTheTapWinsOverTheMarkAroundItAndThePageCannotMoveTheMark() async throws {
    let (view, script) = await page(
      """
      <!doctype html><meta name=viewport content="width=device-width"><body style="margin:0;font-size:40px">
      <div id=plain>Costs</div><a id=link href="https://example.com">fall</a></body>
      """)
    let read = PassageSnapshot.decode(await script.call(PassageScript.read, ["token": 1, "slot": 1]))
    let snapshot = try XCTUnwrap(read)
    _ = await script.call(PassageScript.mark, ["token": 1, "offsets": [0, snapshot.text.utf16.count], "waiting": 0])
    _ = try await view.evaluateJavaScript(
      "CSS.highlights.forEach((one) => one.forEach((range) => range.collapse && range.collapse())); CSS.highlights.clear(); 1")
    let plain = try await hit("plain", view, script)
    let link = try await hit("link", view, script)
    XCTAssertEqual(plain, [0])
    XCTAssertEqual(link, [])
    script.remove(from: view)
  }

  func testAChangedPassageIsNoLongerTappableWhileAnotherStaysAndAClickableElementKeepsItsTap() async throws {
    let (view, script) = await page(
      """
      <!doctype html><meta name=viewport content="width=device-width"><body style="margin:0;font-size:40px">
      <div id=a>Costs fall</div><div id=b>Costs rise</div><div id=c onclick="1">Click</div>
      <div id=d tabindex=0>Focus</div></body>
      """)
    let read = PassageSnapshot.decode(await script.call(PassageScript.read, ["token": 1, "slot": 1]))
    let body = try XCTUnwrap(read).text
    let quotes = ["Costs fall", "Costs rise", "Click", "Focus"].map { offsets($0, in: body) }
    _ = await script.call(
      PassageScript.mark, ["token": 1, "offsets": quotes.flatMap { [$0.lowerBound, $0.upperBound] }, "waiting": 0])
    let before = [try await hit("a", view, script), try await hit("b", view, script)]
    XCTAssertEqual(before, [[0], [1]])
    let clickable = [try await hit("c", view, script), try await hit("d", view, script)]
    XCTAssertEqual(clickable, [[], []])
    _ = try await view.evaluateJavaScript("document.getElementById('a').firstChild.insertData(5, ' do not'); 1")
    let after = [try await hit("a", view, script), try await hit("b", view, script)]
    XCTAssertEqual(after, [[], [1]])
    script.remove(from: view)
  }

  func testAPageThatKeepsChangingNeverLosesAMarkThatWasOnlyNotCheckedInTime() async throws {
    let (view, script) = await page(
      """
      <!doctype html><body><div id=clock>0</div><div id=heavy>Start</div><script>
      const heavy = document.getElementById('heavy');
      for (let index = 0; index < 60000; index += 1) heavy.appendChild(document.createElement('i'));
      heavy.append('Finish');
      </script></body>
      """)
    let read = PassageSnapshot.decode(await script.call(PassageScript.read, ["token": 1, "slot": 1]))
    let body = try XCTUnwrap(read).text
    let quote = offsets("StartFinish", in: body)
    let numbers = (0..<PassageLimits.marks).flatMap { _ in [quote.lowerBound, quote.upperBound] }
    let marked = await script.call(PassageScript.mark, ["token": 1, "offsets": numbers, "waiting": 0])
    XCTAssertEqual(PassageValue.bool(marked), true)
    _ = try await view.evaluateJavaScript(
      "setInterval(() => { document.getElementById('clock').firstChild.data = String(Date.now()); }, 100); 1")
    try await Task.sleep(for: .seconds(3))
    let kept = try await view.evaluateJavaScript("[...CSS.highlights.values()].reduce((sum, one) => sum + one.size, 0)")
    XCTAssertEqual(kept as? Int, PassageLimits.marks)
    script.remove(from: view)
  }

  func testAHugeSelectionIsReadOnlyUpToTheLimitWithoutCuttingACharacter() async throws {
    let (view, script) = await page(
      """
      <!doctype html><body><p id=p></p><script>
      document.getElementById('p').textContent = 'x'.repeat(\(PassageLimits.selected - 1)) + '\u{1F600}'.repeat(600000);
      getSelection().selectAllChildren(document.getElementById('p'));
      </script></body>
      """)
    let read = PassageSnapshot.decode(await script.call(PassageScript.read, ["token": 1, "slot": 0]))
    let snapshot = try XCTUnwrap(read)
    XCTAssertTrue(snapshot.over)
    XCTAssertEqual(snapshot.selected, String(repeating: "x", count: PassageLimits.selected - 1))
    script.remove(from: view)
  }

  private func hit(_ id: String, _ view: WKWebView, _ script: WebPassageScript) async throws -> [Int] {
    let point = try await view.callAsyncJavaScript(
      "const r = document.getElementById(id).getBoundingClientRect(); return [r.left + 10, r.top + r.height / 2];",
      arguments: ["id": id], in: nil, contentWorld: .page)
    let at = try XCTUnwrap(point as? [Double])
    let found = await script.call(PassageScript.hit, ["token": 1, "pageX": at[0], "pageY": at[1]])
    return PassageValue.indexes(found, below: 4)
  }
}

@MainActor
private final class LoadWaiter: NSObject, WKNavigationDelegate {
  private var continuation: CheckedContinuation<Void, Never>?
  private var done = false

  func wait() async {
    if done { return }
    await withCheckedContinuation { continuation = $0 }
  }

  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    done = true
    continuation?.resume()
    continuation = nil
  }
}

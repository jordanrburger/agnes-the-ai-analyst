import XCTest

@testable import AgnesPhone

final class ReaderLinkGateTests: XCTestCase {
  private let initial = URL(string: "https://artifacts.example.com/p/s1/v/3/embed?c=abc")!
  private let outside = URL(string: "https://evil.example.com/x?d=secret")!
  private var uptime: TimeInterval = 100

  private func makeGate() -> ReaderLinkGate {
    ReaderLinkGate(now: { [unowned self] in uptime })
  }

  private func click(
    _ gate: inout ReaderLinkGate, _ url: URL? = nil, main: Bool = true, link: Bool = true, assistive: Bool = false
  ) -> ReaderVerdict {
    gate.decide(
      url: url ?? outside, mainFrame: main, linkActivated: link, assistive: assistive,
      policy: ReaderPolicy(readerURL: "https://artifacts.example.com/p/s1", initial: initial))
  }

  func testAScriptClickWithoutATouchOpensNothingInAnyFrame() {
    var gate = makeGate()
    let targets = [
      outside, URL(string: "https://artifacts.example.com/p/other")!,
      URL(string: "https://artifacts.example.com/p/s1/pages/pg_2")!, URL(string: "tel:123")!,
      URL(string: "mailto:a@example.com")!,
    ]
    for url in targets {
      XCTAssertEqual(click(&gate, url), .proceed(.cancel), url.absoluteString)
    }
    XCTAssertEqual(click(&gate, outside, main: false), .proceed(.cancel))
    XCTAssertEqual(click(&gate, targets[1], main: false), .proceed(.cancel))
  }

  func testOneTouchAuthorisesOneNavigation() {
    var gate = makeGate()
    gate.tapped()
    uptime += 0.4
    XCTAssertEqual(click(&gate), .proceed(.openOutside(outside)))
    XCTAssertEqual(click(&gate), .proceed(.cancel))
    gate.tapped()
    XCTAssertEqual(click(&gate, main: false), .proceed(.openOutside(outside)))
    XCTAssertEqual(click(&gate, main: false), .proceed(.cancel))
  }

  func testAStaleTouchAuthorisesNothing() {
    var gate = makeGate()
    gate.tapped()
    uptime += 2.1
    XCTAssertEqual(click(&gate), .proceed(.cancel))
  }

  func testATouchBeforeANewDocumentAuthorisesNothing() {
    var gate = makeGate()
    gate.tapped()
    gate.reset()
    XCTAssertEqual(click(&gate), .proceed(.cancel))
  }

  func testFragmentsInTheDocumentNeedNoTouchAndUseUpTheOneThatTappedThem() {
    var gate = makeGate()
    let fragment = URL(string: initial.absoluteString + "#costs")!
    XCTAssertEqual(click(&gate, fragment), .proceed(.allow))
    gate.tapped()
    XCTAssertEqual(click(&gate, fragment), .proceed(.allow))
    XCTAssertEqual(click(&gate), .proceed(.cancel))
  }

  func testARefusedConfirmationIsNotRepeatedUntilATouchOrANewDocument() {
    var gate = makeGate()
    XCTAssertEqual(click(&gate, assistive: true), .confirm(.openOutside(outside)))
    XCTAssertEqual(click(&gate, assistive: true), .proceed(.cancel))
    gate.confirmationEnded(declined: true)
    for _ in 0..<50 {
      uptime += 4
      XCTAssertEqual(click(&gate, assistive: true), .proceed(.cancel))
    }
    gate.tapped()
    uptime += 2
    XCTAssertEqual(click(&gate, assistive: true), .confirm(.openOutside(outside)))
    gate.confirmationEnded(declined: true)
    gate.reset()
    XCTAssertEqual(click(&gate, assistive: true), .confirm(.openOutside(outside)))
    gate.confirmationEnded(declined: true)
    gate.held()
    XCTAssertEqual(click(&gate), .confirm(.openOutside(outside)))
    gate.confirmationEnded(declined: false)
    XCTAssertEqual(click(&gate, link: false, assistive: true), .proceed(.cancel))
  }

  func testALongPressMenuAsksOnceInsteadOfOpening() {
    var gate = makeGate()
    gate.held()
    uptime += 5
    XCTAssertEqual(click(&gate), .confirm(.openOutside(outside)))
    gate.confirmationEnded(declined: false)
    XCTAssertEqual(click(&gate), .proceed(.cancel))
  }

  func testOnlyAStillSingleFingerTouchIsATap() {
    func outcome(moveTo x: CGFloat = 0, fingers: Int = 1, lasting: TimeInterval = 0.1, cancelled: Bool = false)
      -> ReaderTouchTracker.Outcome
    {
      var tracker = ReaderTouchTracker()
      tracker.began(at: .zero, time: 10, touches: fingers)
      tracker.moved(to: CGPoint(x: x, y: 0))
      return tracker.ended(at: .zero, time: 10 + lasting, cancelled: cancelled)
    }
    XCTAssertEqual(outcome(), .tap)
    XCTAssertEqual(outcome(moveTo: 40), .none)
    XCTAssertEqual(outcome(fingers: 2), .none)
    XCTAssertEqual(outcome(cancelled: true), .none)
    XCTAssertEqual(outcome(lasting: 0.8), .hold)
    XCTAssertEqual(outcome(lasting: 0.8, cancelled: true), .hold)
  }

  func testOnlySecureLinksMailAndPhoneLeaveTheApp() {
    var gate = makeGate()
    gate.tapped()
    XCTAssertEqual(click(&gate, URL(string: "http://example.com/")!), .proceed(.cancel))
    gate.tapped()
    let mail = URL(string: "mailto:a@example.com?subject=x")!
    XCTAssertEqual(click(&gate, mail), .proceed(.openOutside(mail)))
    XCTAssertEqual(click(&gate, URL(string: "tel:123")!, main: false, link: false), .proceed(.cancel))
  }

  func testTheConfirmationNamesTheWholeDestination() {
    XCTAssertEqual(
      ArtifactReading.destination(URL(string: "https://bank.example.com@login.evil.example.net/a")!),
      "login.evil.example.net")
    XCTAssertEqual(ArtifactReading.destination(URL(string: "mailto:a@example.com?body=x")!), "mailto:a@example.com")
    XCTAssertEqual(ArtifactReading.destination(URL(string: "tel:123")!), "tel:123")
  }
}

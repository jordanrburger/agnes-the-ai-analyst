import XCTest

@testable import AgnesPhone

final class ReaderLinkGateTests: XCTestCase {
  private let initial = URL(string: "https://artifacts.example.com/p/s1/v/3/embed?c=abc")!
  private let outside = URL(string: "https://evil.example.com/x?d=secret")!
  private let point = CGPoint(x: 10, y: 20)
  private var uptime: TimeInterval = 100

  private func makeGate() -> ReaderLinkGate {
    ReaderLinkGate(now: { [unowned self] in uptime })
  }

  private func click(
    _ gate: inout ReaderLinkGate, _ url: URL? = nil, main: Bool = true, link: Bool = true, assistive: Bool = false,
    inApp: Bool = false
  ) -> ReaderVerdict {
    gate.decide(
      url: url ?? outside, mainFrame: main, linkActivated: link, assistive: assistive,
      policy: ReaderPolicy(readerURL: "https://artifacts.example.com/p/s1", initial: initial),
      routesInApp: { _ in inApp })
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
    gate.tapped(at: point)
    uptime += 0.4
    XCTAssertEqual(click(&gate), .check(.openOutside(outside), at: point))
    XCTAssertEqual(click(&gate), .proceed(.cancel))
    gate.tapped(at: point)
    XCTAssertEqual(click(&gate, main: false), .check(.openOutside(outside), at: point))
    XCTAssertEqual(click(&gate, main: false), .proceed(.cancel))
  }

  func testAStaleTouchAuthorisesNothing() {
    var gate = makeGate()
    gate.tapped(at: point)
    uptime += 2.1
    XCTAssertEqual(click(&gate), .proceed(.cancel))
  }

  func testATouchBeforeANewDocumentAuthorisesNothing() {
    var gate = makeGate()
    gate.tapped(at: point)
    gate.reset()
    XCTAssertEqual(click(&gate), .proceed(.cancel))
  }

  func testFragmentsInTheDocumentNeedNoTouchAndUseUpTheOneThatTappedThem() {
    var gate = makeGate()
    let fragment = URL(string: initial.absoluteString + "#costs")!
    XCTAssertEqual(click(&gate, fragment), .proceed(.allow))
    gate.tapped(at: point)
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
    gate.tapped(at: point)
    uptime += 3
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

  func testATouchedLinkThatMatchesTheDestinationOpensDirectly() {
    var gate = makeGate()
    gate.tapped(at: point)
    XCTAssertEqual(click(&gate), .check(.openOutside(outside), at: point))
    XCTAssertTrue(ReaderLinkGate.matches(outside.absoluteString, destination: outside))
    XCTAssertEqual(
      gate.resolve(.openOutside(outside), matchesTouchedLink: true), .proceed(.openOutside(outside)))
  }

  func testAnotherLinkOrAFailedLookupUnderTheTouchIsNoMatch() {
    XCTAssertFalse(ReaderLinkGate.matches("https://evil.example.com/x?d=other", destination: outside))
    XCTAssertFalse(ReaderLinkGate.matches("https://evil.example.com/x", destination: outside))
    XCTAssertFalse(ReaderLinkGate.matches(nil, destination: outside))
  }

  func testAMismatchAsksOncePerTapEvenAfterARefusal() {
    var gate = makeGate()
    for _ in 0..<3 {
      gate.tapped(at: point)
      XCTAssertEqual(click(&gate), .check(.openOutside(outside), at: point))
      XCTAssertEqual(
        gate.resolve(.openOutside(outside), matchesTouchedLink: false), .confirm(.openOutside(outside)))
      XCTAssertEqual(gate.resolve(.openOutside(outside), matchesTouchedLink: false), .proceed(.cancel))
      gate.confirmationEnded(declined: true)
      XCTAssertEqual(gate.resolve(.openOutside(outside), matchesTouchedLink: false), .proceed(.cancel))
      XCTAssertEqual(click(&gate, assistive: true), .proceed(.cancel))
    }
  }

  func testATouchAloneStillOpensPagesAndArtifactsInTheApp() {
    var gate = makeGate()
    gate.tapped(at: point)
    XCTAssertEqual(
      click(&gate, URL(string: "https://artifacts.example.com/p/s1/pages/pg_2")!),
      .proceed(.showPage("pg_2", fragment: nil, version: nil)))
    gate.tapped(at: point)
    XCTAssertEqual(
      click(&gate, URL(string: "https://artifacts.example.com/p/other")!),
      .proceed(.openArtifact(ArtifactLink(ref: .share("other")))))
    gate.tapped(at: point)
    XCTAssertEqual(click(&gate, inApp: true), .proceed(.openOutside(outside)))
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
    gate.tapped(at: point)
    XCTAssertEqual(click(&gate, URL(string: "http://example.com/")!), .proceed(.cancel))
    gate.tapped(at: point)
    let mail = URL(string: "mailto:a@example.com?subject=x")!
    XCTAssertEqual(click(&gate, mail), .check(.openOutside(mail), at: point))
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

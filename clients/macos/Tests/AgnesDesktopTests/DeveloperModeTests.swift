import XCTest

@testable import AgnesDesktop

@MainActor
final class DeveloperModeTests: XCTestCase {
  /// Fix round 1, Important 2: an injected defaults double — never
  /// `UserDefaults.standard` — so a run of this class leaves nothing
  /// behind for another test or another run to trip over.
  ///
  /// Fix round 2, Minor N4: `UserDefaults(suiteName:)` — even with a fixed
  /// name, `removePersistentDomain`, AND an explicit file delete in
  /// `tearDown` — still leaves a `.plist` file under
  /// `~/Library/Preferences` on this machine (confirmed empirically: the
  /// file reappears after a full-suite run despite all three cleanup
  /// steps, matching the re-review's own probe of three variants). The
  /// only fully reliable fix is to never touch disk at all: `AppModel` now
  /// takes `any AppDefaultsProviding` (`ViewModels/AppModel.swift`), and
  /// tests inject `InMemoryAppDefaults` — a volatile, dictionary-backed
  /// double.
  private var testDefaults: InMemoryAppDefaults!

  override func setUp() {
    super.setUp()
    testDefaults = InMemoryAppDefaults()
  }

  override func tearDown() {
    testDefaults = nil
    super.tearDown()
  }

  private func model() -> AppModel {
    AppModel(cli: ChatTestCLI(), defaults: testDefaults)
  }

  /// Spec 3.6: "one switch, "Show developer tools", off by default,
  /// persisted per machine."
  func testDeveloperModeIsOffByDefaultAndHidesEverything() {
    let app = model()
    XCTAssertFalse(app.isDeveloperModeEnabled)
    XCTAssertFalse(app.isDeveloperMenuVisible)
    XCTAssertFalse(app.isChatInspectorVisible)
  }

  func testEnablingShowsTheMenuAndPersists() {
    let app = model()
    app.setDeveloperMode(true)
    XCTAssertTrue(app.isDeveloperMenuVisible)
    XCTAssertTrue(testDefaults.bool(forKey: AppModel.developerModeKey))

    // A second instance over the SAME defaults double (a relaunch on this
    // machine) reads the persisted value back.
    let reloaded = AppModel(cli: ChatTestCLI(), defaults: testDefaults)
    XCTAssertTrue(reloaded.isDeveloperModeEnabled)
  }

  /// Fix round 1, Critical 1: `isDeveloperMenuVisible` is the flag
  /// `AgnesDesktopApp` wraps its `CommandMenu` in (`if
  /// model.isDeveloperMenuVisible { CommandMenu(...) }`), so the menu is
  /// conditionally PRESENT rather than merely disabled. This test pins the
  /// flag on both sides of the switch; the actual absence of the menu item
  /// from the menu bar is a `Scene`-builder concern XCTest cannot drive
  /// headlessly, and is instead verified by inspection (see the fix-round-1
  /// report entry for C1).
  func testDeveloperMenuVisibilityFollowsTheSwitchExactly() {
    let app = model()
    XCTAssertFalse(app.isDeveloperMenuVisible)
    app.setDeveloperMode(true)
    XCTAssertTrue(app.isDeveloperMenuVisible)
    app.setDeveloperMode(false)
    XCTAssertFalse(app.isDeveloperMenuVisible)
  }

  /// Fix round 1, Important 1 (ruling, replacing the old pinned test):
  /// turning the switch off while a one-shot run is active leaves an
  /// ALREADY-OPEN window alone — it does not get auto-dismissed the
  /// instant the run finishes. Only the menu disappears; the window stays
  /// open until the user closes it themselves. Routes through
  /// `oneShotWindowDidAppear()` (the real production entry point, fix
  /// round 2, Minor N3) rather than setting `isOneShotWindowOpen` by hand.
  func testTurningItOffDuringARunLeavesAnAlreadyOpenWindowAlone() {
    let app = model()
    app.setDeveloperMode(true)
    app.beginRunForTesting()
    XCTAssertTrue(app.oneShotWindowDidAppear(), "developer mode on: the window may appear")

    app.setDeveloperMode(false)

    XCTAssertFalse(app.isDeveloperMenuVisible)
    XCTAssertTrue(
      app.isOneShotWindowOpen,
      "an already-open window must not be auto-dismissed by the switch")

    app.finishRunForTesting()
    XCTAssertTrue(
      app.isOneShotWindowOpen,
      "the window stays open until the user closes it — a run finishing must not "
        + "yank it away out from under them")
  }

  /// Fix round 1, Important 3: `keepsOneShotWindowOpen` gates a FRESH
  /// appearance of the window scene (restoration, the automatic macOS
  /// Window menu) — it is `true` whenever developer mode is on OR a run is
  /// active, independent of whether `isOneShotWindowOpen` happens to be
  /// set, so a revived window can be told apart from a legitimately open
  /// one at appear time.
  func testKeepsOneShotWindowOpenGatesAFreshAppearanceIndependentlyOfTheOpenFlag() {
    let app = model()
    XCTAssertFalse(app.keepsOneShotWindowOpen, "switch off, no run: a fresh appearance is refused")

    app.setDeveloperMode(true)
    XCTAssertTrue(app.keepsOneShotWindowOpen, "switch on: a fresh appearance is allowed")

    app.setDeveloperMode(false)
    app.beginRunForTesting()
    XCTAssertTrue(app.keepsOneShotWindowOpen, "switch off but a run is active: still allowed")

    app.finishRunForTesting()
    XCTAssertFalse(app.keepsOneShotWindowOpen, "switch off, run over: refused again")
  }

  /// Fix round 2, Important N1 (a): the re-review's exact sequence — a run
  /// finishes with the switch off, after the window is already showing
  /// its workspace. `OneShotRunWindowContent.showsWorkspace` (now
  /// `internal`, fix round 2, Minor N1/N3) must still read `true`: the
  /// latch set at appear must not be revoked by a later state change.
  func testAnswerStaysVisibleWhenARunFinishesWithTheSwitchOff() {
    let app = model()
    app.setDeveloperMode(true)
    app.beginRunForTesting()
    XCTAssertTrue(app.oneShotWindowDidAppear())

    let content = OneShotRunWindowContent(model: app)
    XCTAssertTrue(content.showsWorkspace, "allowed appearance: the workspace shows")

    app.setDeveloperMode(false)
    app.finishRunForTesting()

    XCTAssertTrue(
      content.showsWorkspace,
      "the latch must not be re-evaluated after appear — a run finishing or the switch "
        + "flipping off must not blank an already-showing window")
  }

  /// Fix round 2, Important N1 (b): a window revived (restoration, the
  /// automatic macOS Window menu) with the switch off and no run active
  /// must render the empty/closing state, never the developer workspace.
  func testRestoredWindowWithTheSwitchOffRendersTheEmptyState() {
    let app = model()
    let content = OneShotRunWindowContent(model: app)

    XCTAssertFalse(app.oneShotWindowDidAppear(), "switch off, no run: the appearance is refused")
    XCTAssertFalse(
      content.showsWorkspace, "a refused appearance renders the empty state, not the workspace")
  }

  /// Fix round 2, Important N1 (c): repeatedly appearing (or appearing
  /// after a close) must be a deterministic, one-shot decision each time —
  /// never a flip-flop or a self-closing loop.
  func testRepeatedAppearIsIdempotentAndNeverLoops() {
    let app = model()
    app.setDeveloperMode(true)
    XCTAssertTrue(app.oneShotWindowDidAppear())
    XCTAssertTrue(app.oneShotWindowDidAppear(), "a second appear while still allowed stays allowed")

    app.oneShotWindowDidClose()
    XCTAssertFalse(app.isOneShotWindowOpen)

    app.setDeveloperMode(false)
    XCTAssertFalse(
      app.oneShotWindowDidAppear(),
      "closed, then a revival attempt with the switch off: refused once, not a loop")
    XCTAssertFalse(app.isOneShotWindowOpen)
  }

  /// Fix round 1, Critical 3 / fix round 2, Minor N3: the real bug was that
  /// nothing ever cleared `isOneShotWindowOpen` on a user-initiated close,
  /// so the Developer menu's "One-shot run…" action became a permanent
  /// no-op after the first close. This exercises the actual production
  /// entry points (`oneShotWindowDidAppear()` / `oneShotWindowDidClose()`,
  /// which `OneShotRunWindowContent.onAppear`/`onDisappear` call) rather
  /// than assigning the flag directly.
  func testWindowCanReopenAfterAClose() {
    let app = model()
    app.setDeveloperMode(true)
    XCTAssertTrue(app.oneShotWindowDidAppear())

    app.oneShotWindowDidClose()
    XCTAssertFalse(app.isOneShotWindowOpen)

    XCTAssertTrue(
      app.oneShotWindowDidAppear(),
      "closing the window must not leave anything stuck such that reopening is refused")
  }

  /// Spec 3.6: the inspector is hidden unless Developer mode is on.
  func testInspectorVisibilityRequiresDeveloperMode() {
    let app = model()
    app.isChatInspectorVisible = true
    XCTAssertFalse(app.isChatInspectorVisible, "the inspector cannot be shown with the switch off")
    app.setDeveloperMode(true)
    app.isChatInspectorVisible = true
    XCTAssertTrue(app.isChatInspectorVisible)
  }

  /// Spec 3.6: "persisted per machine" — never per account. Sign-out has no
  /// hook into `AppModel`'s developer-mode key at all, so the guarantee
  /// holds by construction; this test documents that by exercising the
  /// only two things that could plausibly reset it (a fresh `AppModel`
  /// instance, as a relaunch would produce) and confirming the switch
  /// survives.
  func testDeveloperModeSurvivesANewAppModelInstanceOverTheSameMachine() {
    let app = model()
    app.setDeveloperMode(true)

    // A brand new AppModel over the same defaults double is what a
    // relaunch — including one after sign-out/sign-in — looks like from
    // this type's point of view; nothing about identity ever reaches this
    // key.
    let afterRelaunch = AppModel(cli: ChatTestCLI(), defaults: testDefaults)
    XCTAssertTrue(afterRelaunch.isDeveloperModeEnabled)
  }
}

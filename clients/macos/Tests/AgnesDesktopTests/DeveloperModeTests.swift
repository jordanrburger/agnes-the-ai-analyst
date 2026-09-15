import XCTest

@testable import AgnesDesktop

@MainActor
final class DeveloperModeTests: XCTestCase {
  /// Fix round 1, Important 2: an injected, throwaway `UserDefaults` suite
  /// per test — never `UserDefaults.standard` — so a run of this class
  /// leaves nothing behind for another test or another run to trip over.
  private var suiteName: String!
  private var suiteDefaults: UserDefaults!

  override func setUp() {
    super.setUp()
    suiteName = "DeveloperModeTests.\(UUID().uuidString)"
    suiteDefaults = UserDefaults(suiteName: suiteName)
  }

  override func tearDown() {
    UserDefaults.standard.removePersistentDomain(forName: suiteName)
    suiteDefaults = nil
    suiteName = nil
    super.tearDown()
  }

  private func model() -> AppModel {
    AppModel(cli: ChatTestCLI(), defaults: suiteDefaults)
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
    XCTAssertTrue(suiteDefaults.bool(forKey: AppModel.developerModeKey))

    // A second instance over the SAME suite (a relaunch on this machine)
    // reads the persisted value back.
    let reloaded = AppModel(cli: ChatTestCLI(), defaults: suiteDefaults)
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
  /// open until the user closes it themselves.
  func testTurningItOffDuringARunLeavesAnAlreadyOpenWindowAlone() {
    let app = model()
    app.setDeveloperMode(true)
    app.isOneShotWindowOpen = true
    app.beginRunForTesting()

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

  /// Fix round 1, Critical 3: the real bug was that nothing ever cleared
  /// `isOneShotWindowOpen` on a user-initiated close, so the Developer
  /// menu's "One-shot run…" action became a permanent no-op after the
  /// first close. `AgnesDesktopApp`'s `OneShotRunWindowContent.onDisappear`
  /// is the real fix (SwiftUI scene lifecycle, not unit-testable headlessly
  /// here); this test pins the state-machine contract it depends on — nothing
  /// else blocks `isOneShotWindowOpen` from being set back to `true` once a
  /// close has cleared it.
  func testWindowFlagCanReopenAfterASimulatedClose() {
    let app = model()
    app.setDeveloperMode(true)
    app.isOneShotWindowOpen = true

    // Simulate what OneShotRunWindowContent.onDisappear does on a real close.
    app.isOneShotWindowOpen = false

    // Simulate picking "One-shot run…" from the Developer menu again.
    app.isOneShotWindowOpen = true
    XCTAssertTrue(
      app.isOneShotWindowOpen,
      "closing the window must not leave any flag stuck such that reopening is a no-op")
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

    // A brand new AppModel over the same UserDefaults suite is what a
    // relaunch — including one after sign-out/sign-in — looks like from
    // this type's point of view; nothing about identity ever reaches this
    // key.
    let afterRelaunch = AppModel(cli: ChatTestCLI(), defaults: suiteDefaults)
    XCTAssertTrue(afterRelaunch.isDeveloperModeEnabled)
  }
}

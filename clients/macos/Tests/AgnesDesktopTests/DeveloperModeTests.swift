import XCTest

@testable import AgnesDesktop

@MainActor
final class DeveloperModeTests: XCTestCase {
  private func model() -> AppModel {
    let defaults = UserDefaults.standard
    defaults.removeObject(forKey: AppModel.developerModeKey)
    return AppModel(cli: ChatTestCLI())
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
    XCTAssertTrue(UserDefaults.standard.bool(forKey: AppModel.developerModeKey))

    let reloaded = AppModel(cli: ChatTestCLI())
    XCTAssertTrue(reloaded.isDeveloperModeEnabled)
  }

  /// Spec 3.6: "Turning the switch off while a one-shot run is active keeps
  /// that window and its Stop control until the run ends; only the menu
  /// disappears."
  func testTurningItOffDuringARunKeepsTheWindow() {
    let app = model()
    app.setDeveloperMode(true)
    app.isOneShotWindowOpen = true
    app.beginRunForTesting()

    app.setDeveloperMode(false)

    XCTAssertFalse(app.isDeveloperMenuVisible)
    XCTAssertTrue(app.keepsOneShotWindowOpen, "an active run keeps its window")

    app.finishRunForTesting()
    XCTAssertFalse(app.keepsOneShotWindowOpen)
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
}

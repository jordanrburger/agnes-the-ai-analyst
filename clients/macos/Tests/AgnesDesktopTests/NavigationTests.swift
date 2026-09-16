import XCTest

@testable import AgnesDesktop

@MainActor
final class NavigationTests: XCTestCase {
  /// Spec 6: "settings and the one-shot runner leave the destination list";
  /// spec 3.1: "Removed from the rail: Marketplace, One-shot runs, Settings
  /// as a destination."
  func testDestinationsAreTheWebsFour() {
    XCTAssertEqual(
      AppModel.Destination.allCases.map(\.rawValue), ["chat", "chats", "library", "agents"])
  }

  /// Spec 3.1 item 6: Agents is "shown only when the account has
  /// can_agent_profiles".
  func testAgentsIsGatedOnTheFeatureFlag() throws {
    var identity = try AgnesCLIOutputParser.parseWhoami(CLIFixture.text("handauthored_whoami"))
    XCTAssertTrue(AppModel.Destination.agents.isVisible(for: identity))

    let withoutAgents = try CLIFixture.text("handauthored_whoami")
      .replacingOccurrences(of: "\"can_agent_profiles\": true", with: "\"can_agent_profiles\": false")
    identity = try AgnesCLIOutputParser.parseWhoami(withoutAgents)
    XCTAssertFalse(AppModel.Destination.agents.isVisible(for: identity))
    XCTAssertTrue(AppModel.Destination.library.isVisible(for: identity))
    XCTAssertTrue(AppModel.Destination.chat.isVisible(for: identity))
  }

  /// Review round 1, Important 1: the web's `RAIL_RECENT_LIMIT` is 5
  /// (`app/web/static/js/rail_history.js:71`, mirrored in `chat.js:2115`),
  /// not 8 — pinned literally so a future edit can't drift back to the
  /// wrong number and still pass the self-referential cap test below.
  func testRecentLimitMatchesTheWebsConstant() {
    XCTAssertEqual(RailModel.recentLimit, 5)
  }

  /// Spec 3.1 item 4: Pinned first, then Recent, capped.
  func testRailSplitsPinnedFromRecentAndCapsRecent() {
    let rows = (1...(RailModel.recentLimit + 3)).map { index in
      ConversationRow(
        id: "s\(index)", title: "Chat \(index)",
        lastMessageAt: "2026-09-1\(index % 10)T10:00:00Z",
        pinned: index == 2)
    }
    XCTAssertEqual(RailModel.pinned(from: rows).map(\.id), ["s2"])
    let recent = RailModel.recent(from: rows, limit: RailModel.recentLimit)
    XCTAssertEqual(recent.count, RailModel.recentLimit)
    XCTAssertFalse(recent.contains { $0.id == "s2" }, "a pinned row is not repeated under Recent")
  }

  /// Spec 3.5: the Chats page shows the archived filter, so an archived row
  /// never appears in the rail's Recent list.
  func testArchivedRowsAreNotInTheRail() {
    let rows = [
      ConversationRow(id: "a", title: "Live", archived: false),
      ConversationRow(id: "b", title: "Archived", archived: true),
    ]
    XCTAssertEqual(RailModel.recent(from: rows, limit: RailModel.recentLimit).map(\.id), ["a"])
  }

  /// Review round 1, Important 2: the onboarding card is gated on a chat
  /// grant and an incomplete journey only — `started` plays no part.
  /// `_app_rail.html:845` gates on `can_chat and not _admin_page`; the
  /// completed state is hidden by CSS, never by a "started" check.
  func testOnboardingCardShowsWheneverIncompleteRegardlessOfStarted() {
    let zeroSteps = AccountJourney(started: false, completedSteps: 0, totalSteps: 6)
    XCTAssertTrue(RailModel.showsOnboardingCard(canChat: true, journey: zeroSteps))

    let partial = AccountJourney(started: true, completedSteps: 3, totalSteps: 6)
    XCTAssertTrue(RailModel.showsOnboardingCard(canChat: true, journey: partial))

    let complete = AccountJourney(started: true, completedSteps: 6, totalSteps: 6)
    XCTAssertFalse(RailModel.showsOnboardingCard(canChat: true, journey: complete))

    XCTAssertFalse(
      RailModel.showsOnboardingCard(canChat: false, journey: partial),
      "no chat grant, no card, however incomplete the journey")
    XCTAssertFalse(RailModel.showsOnboardingCard(canChat: true, journey: nil))
  }

  /// `_app_rail.html:964`: `{% if _journey.done %}Continue setup{% else %}Set
  /// up {{ brand }}{% endif %}` — "done" is `completed_steps > 0`, not
  /// `started`.
  func testOnboardingTitleIsSetUpAtZeroStepsAndContinueOtherwise() {
    XCTAssertEqual(
      RailModel.onboardingTitle(completedSteps: 0, brand: "Agnes"),
      Vocabulary.railSetUp(brand: "Agnes"))
    XCTAssertEqual(
      RailModel.onboardingTitle(completedSteps: 1, brand: "Agnes"), Vocabulary.railContinueSetup)
    XCTAssertEqual(
      RailModel.onboardingTitle(completedSteps: 3, brand: "Agnes"), Vocabulary.railContinueSetup)
  }

  /// Task 3: the rail's expanded/collapsed widths and the collapse toggle
  /// preference persist across launches (spec 3.1).
  ///
  /// Final review, M4: this used to mutate `UserDefaults.standard` — the
  /// developer's REAL preference domain — rather than an isolated double.
  /// `DeveloperModeTests` sets the better precedent (`InMemoryAppDefaults`,
  /// a volatile, dictionary-backed `AppDefaultsProviding`); one shared
  /// instance across both `AppModel`s is what actually proves persistence,
  /// without ever touching a real preferences file.
  func testRailCollapsedStatePersistsAcrossModelInstances() {
    let sharedDefaults = InMemoryAppDefaults()

    let first = AppModel(cli: ChatTestCLI(), defaults: sharedDefaults)
    XCTAssertFalse(first.isRailCollapsed)
    first.isRailCollapsed = true

    let second = AppModel(cli: ChatTestCLI(), defaults: sharedDefaults)
    XCTAssertTrue(second.isRailCollapsed)
  }
}

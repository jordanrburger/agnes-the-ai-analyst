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

  /// Task 3: the rail's expanded/collapsed widths and the collapse toggle
  /// preference persist across launches (spec 3.1).
  func testRailCollapsedStatePersistsAcrossModelInstances() {
    let key = "agnesRailCollapsed"
    UserDefaults.standard.removeObject(forKey: key)
    defer { UserDefaults.standard.removeObject(forKey: key) }

    let first = AppModel(cli: ChatTestCLI())
    XCTAssertFalse(first.isRailCollapsed)
    first.isRailCollapsed = true

    let second = AppModel(cli: ChatTestCLI())
    XCTAssertTrue(second.isRailCollapsed)
  }
}

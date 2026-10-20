import Foundation
import XCTest

@testable import AgnesCore
@testable import AgnesDesktop

@MainActor
final class ChatDashboardModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  private func date(hour: Int, minute: Int = 0) -> Date {
    var components = DateComponents()
    components.year = 2026
    components.month = 9
    components.day = 15
    components.hour = hour
    components.minute = minute
    return Calendar(identifier: .gregorian).date(from: components)!
  }

  /// Spec 3.2: "Good morning / afternoon / evening, {first name}" on the
  /// local clock.
  func testGreetingFollowsTheLocalClock() {
    let calendar = Calendar(identifier: .gregorian)
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: date(hour: 9), firstName: "Ada", calendar: calendar),
      Vocabulary.chatGreetingMorning(firstName: "Ada"))
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: date(hour: 14), firstName: "Ada", calendar: calendar),
      Vocabulary.chatGreetingAfternoon(firstName: "Ada"))
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: date(hour: 21), firstName: "Ada", calendar: calendar),
      Vocabulary.chatGreetingEvening(firstName: "Ada"))
  }

  /// `now` is refreshed every time `refresh(executable:)` runs — which
  /// `RefreshCoordinator` already calls on the spec 3.9 visibility timer —
  /// so a window left open across an hour boundary re-evaluates the
  /// greeting on the next such refresh instead of being stuck on whatever
  /// it said when the view first appeared. The two boundaries the greeting
  /// actually switches on: 11:59 -> 12:00 (morning -> afternoon,
  /// `afternoonStartHour`) and 17:59 -> 18:00 (afternoon -> evening,
  /// `eveningStartHour`).
  func testGreetingReEvaluatesAcrossAnHourBoundaryOnRefresh() async throws {
    let calendar = Calendar(identifier: .gregorian)
    var current = date(hour: 11, minute: 59)
    let cli = ChatTestCLI()
    cli.suggestionsResult = .success([])
    let model = ChatDashboardModel(cli: cli, clock: { current })

    await model.refresh(executable: executable)
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: model.now, firstName: "Ada", calendar: calendar),
      Vocabulary.chatGreetingMorning(firstName: "Ada"))

    current = date(hour: 12, minute: 0)
    await model.refresh(executable: executable)
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: model.now, firstName: "Ada", calendar: calendar),
      Vocabulary.chatGreetingAfternoon(firstName: "Ada"))

    current = date(hour: 17, minute: 59)
    await model.refresh(executable: executable)
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: model.now, firstName: "Ada", calendar: calendar),
      Vocabulary.chatGreetingAfternoon(firstName: "Ada"))

    current = date(hour: 18, minute: 0)
    await model.refresh(executable: executable)
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: model.now, firstName: "Ada", calendar: calendar),
      Vocabulary.chatGreetingEvening(firstName: "Ada"))
  }

  /// Spec 3.8's "typed error from any command maps to the signed-out
  /// state" — `LibraryBrowseModel`/`AgentsBrowseModel`/ `ChatsBrowseModel`
  /// all forward this; `ChatDashboardModel` had no such callback at all.
  func testAuthenticationFailureFromSuggestionsIsForwarded() async {
    let cli = ChatTestCLI()
    cli.suggestionsResult = .failure(
      AgnesCLIError.typed(code: "not_signed_in", message: "Not signed in."))
    let model = ChatDashboardModel(cli: cli)
    var forwarded: [Error] = []
    model.onAuthenticationFailure = { forwarded.append($0) }

    await model.refresh(executable: executable)

    XCTAssertEqual(forwarded.count, 1)
    XCTAssertTrue((forwarded.first as? AgnesCLIError)?.isAuthenticationFailure == true)
  }

  /// A non-authentication failure must not fire the callback.
  func testNonAuthenticationFailureDoesNotFireTheCallback() async {
    let cli = ChatTestCLI()
    cli.suggestionsResult = .failure(AgnesCLIError.invalidJSON("boom"))
    let model = ChatDashboardModel(cli: cli)
    var forwarded: [Error] = []
    model.onAuthenticationFailure = { forwarded.append($0) }

    await model.refresh(executable: executable)

    XCTAssertTrue(forwarded.isEmpty)
  }

  /// Spec 3.2: "a failed fetch shows "Couldn't load suggestions" and a retry,
  /// never the empty state."
  func testAFailedFetchIsNotTheEmptyState() async throws {
    let cli = ChatTestCLI()
    cli.suggestionsResult = .failure(AgnesCLIError.invalidJSON("boom"))
    let model = ChatDashboardModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertEqual(model.loadState, .failed)
    XCTAssertTrue(model.suggestions.isEmpty)
    XCTAssertEqual(model.statusText, Vocabulary.chatSuggestionsFailed)
    // The failed state keeps its single line — the second line is only
    // for a genuinely empty, successful fetch.
    XCTAssertNil(model.statusLede(brand: "Agnes"))

    cli.suggestionsResult = .success([])
    await model.refresh(executable: executable)
    XCTAssertEqual(model.loadState, .loaded)
    XCTAssertEqual(model.statusText, Vocabulary.chatSuggestionsEmptyTitle)
    XCTAssertEqual(model.statusLede(brand: "Agnes"), Vocabulary.chatSuggestionsEmptyLede(brand: "Agnes"))
  }

  /// `statusText`'s `needsCLIUpdate` branch, and `invalidate()` resetting
  /// every published field back to its idle state.
  func testNeedsCLIUpdateBranchAndInvalidate() async throws {
    let cli = ChatTestCLI()
    cli.suggestionsResult = .failure(
      AgnesCLIError.typed(code: "command_unavailable", message: "no such command"))
    let model = ChatDashboardModel(cli: cli)

    await model.refresh(executable: executable)
    XCTAssertEqual(model.statusText, Vocabulary.desktopUpdateCLI)

    cli.suggestionsResult = .success(
      try AgnesCLIOutputParser.parseChatSuggestions(
        CLIFixture.text("handauthored_chat_suggestions")))
    await model.refresh(executable: executable)
    XCTAssertEqual(model.loadState, .loaded)
    XCTAssertFalse(model.suggestions.isEmpty)

    model.invalidate()
    XCTAssertEqual(model.loadState, .idle)
    XCTAssertTrue(model.suggestions.isEmpty)
    XCTAssertNil(model.statusText)
  }

  /// A fetch that succeeds but returns only suggestions this build cannot
  /// send (an unrecognised `action.kind`) must still read as "no suggested
  /// actions yet" — never a bare "Suggested for you" heading over nothing.
  func testANonPromptableSuggestionIsTreatedAsEmpty() async throws {
    let cli = ChatTestCLI()
    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let future = try decoder.decode(
      ChatSuggestion.self,
      from: Data(#"{"id":"x","label":"Open Library","action":{"kind":"open_library"}}"#.utf8))
    cli.suggestionsResult = .success([future])
    let model = ChatDashboardModel(cli: cli)

    await model.refresh(executable: executable)

    XCTAssertTrue(model.promptableSuggestions.isEmpty)
    XCTAssertEqual(model.statusText, Vocabulary.chatSuggestionsEmptyTitle)
  }

  func testOnlyPromptSuggestionsAreOffered() async throws {
    let cli = ChatTestCLI()
    cli.suggestionsResult = .success(
      try AgnesCLIOutputParser.parseChatSuggestions(
        CLIFixture.text("handauthored_chat_suggestions")))
    let model = ChatDashboardModel(cli: cli)
    await model.refresh(executable: executable)

    let first = try XCTUnwrap(model.suggestions.first)
    XCTAssertEqual(first.promptText, "Show me who can reach the CRM package.")

    let decoder = JSONDecoder()
    decoder.keyDecodingStrategy = .convertFromSnakeCase
    let future = try decoder.decode(
      ChatSuggestion.self,
      from: Data(#"{"id":"x","label":"Open Library","action":{"kind":"open_library"}}"#.utf8))
    XCTAssertNil(future.promptText, "an unknown action kind must not be sendable")
  }

  /// Suggestions fetched for the previous workspace — an answer or an
  /// error — never land in the dashboard after a workspace change.
  func testSuggestionsCompletingAfterInvalidateAreDropped() async throws {
    let cli = ChatTestCLI()
    cli.suggestionsResult = .success(
      try AgnesCLIOutputParser.parseChatSuggestions(CLIFixture.text("handauthored_chat_suggestions")))
    let dashboard = ChatDashboardModel(cli: cli)
    cli.blockNext("chatSuggestions")
    async let loaded: Void = dashboard.refresh(executable: URL(fileURLWithPath: "/tmp/agnes"))
    await cli.waitUntilBlocked("chatSuggestions")
    dashboard.invalidate()
    cli.resume("chatSuggestions")
    await loaded
    XCTAssertTrue(dashboard.suggestions.isEmpty)
    XCTAssertEqual(dashboard.loadState, .idle)

    cli.suggestionsResult = .failure(AgnesCLIError.invalidJSON("old workspace"))
    cli.blockNext("chatSuggestions")
    async let failed: Void = dashboard.refresh(executable: URL(fileURLWithPath: "/tmp/agnes"))
    await cli.waitUntilBlocked("chatSuggestions")
    dashboard.invalidate()
    cli.resume("chatSuggestions")
    await failed
    XCTAssertEqual(dashboard.loadState, .idle, "the old workspace's failure must not show")
  }
}

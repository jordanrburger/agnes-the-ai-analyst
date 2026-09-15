import Foundation
import XCTest

@testable import AgnesDesktop

@MainActor
final class ChatDashboardModelTests: XCTestCase {
  private let executable = URL(fileURLWithPath: "/tmp/agnes")

  private func date(hour: Int) -> Date {
    var components = DateComponents()
    components.year = 2026
    components.month = 9
    components.day = 15
    components.hour = hour
    return Calendar(identifier: .gregorian).date(from: components)!
  }

  /// Spec 3.2: "Good morning / afternoon / evening, {first name}" on the
  /// local clock.
  func testGreetingFollowsTheLocalClock() {
    let calendar = Calendar(identifier: .gregorian)
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: date(hour: 9), firstName: "Petr", calendar: calendar),
      Vocabulary.chatGreetingMorning(firstName: "Petr"))
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: date(hour: 14), firstName: "Petr", calendar: calendar),
      Vocabulary.chatGreetingAfternoon(firstName: "Petr"))
    XCTAssertEqual(
      ChatDashboardModel.greeting(for: date(hour: 21), firstName: "Petr", calendar: calendar),
      Vocabulary.chatGreetingEvening(firstName: "Petr"))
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

    cli.suggestionsResult = .success([])
    await model.refresh(executable: executable)
    XCTAssertEqual(model.loadState, .loaded)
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
}

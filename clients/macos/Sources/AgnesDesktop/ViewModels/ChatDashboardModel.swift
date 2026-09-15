import Foundation

/// The pre-conversation chat screen: greeting, "Suggested for you", the two
/// doors and the trust line (spec 3.2).
@MainActor
public final class ChatDashboardModel: ObservableObject {
  public enum LoadState: Equatable {
    case idle
    case loaded
    case failed
  }

  @Published public private(set) var suggestions: [ChatSuggestion] = []
  @Published public private(set) var loadState: LoadState = .idle
  @Published public private(set) var needsCLIUpdate = false

  /// Local noon and 18:00 split the three greetings, matching the web.
  static let afternoonStartHour = 12
  static let eveningStartHour = 18

  private let cli: any AgnesCLIProviding

  public init(cli: any AgnesCLIProviding = AgnesCLIClient()) {
    self.cli = cli
  }

  /// Only a `prompt` suggestion this build can send is offered — spec 3.2's
  /// "no suggested actions yet" is about what can actually be shown, not the
  /// raw wire count (Task 7 fix round 1, Minor 13: a fetch that succeeds
  /// with only non-promptable items must not render a bare "Suggested for
  /// you" heading over nothing).
  public var promptableSuggestions: [ChatSuggestion] {
    suggestions.filter { $0.promptText != nil }
  }

  /// A failure is never rendered as "no suggestions yet" (spec 3.2).
  public var statusText: String? {
    switch loadState {
    case .failed: needsCLIUpdate ? Vocabulary.desktopUpdateCLI : Vocabulary.chatSuggestionsFailed
    case .loaded: promptableSuggestions.isEmpty ? Vocabulary.chatSuggestionsEmptyTitle : nil
    case .idle: nil
    }
  }

  /// The empty result's second line (spec 3.2: "Ask {brand} anything below,
  /// or add more relevant sources and capabilities to your Stack") — `nil`
  /// outside the loaded-and-empty state, so a failed fetch keeps its single
  /// line (Task 7 fix round 1, Important 3).
  public func statusLede(brand: String) -> String? {
    guard loadState == .loaded, promptableSuggestions.isEmpty else { return nil }
    return Vocabulary.chatSuggestionsEmptyLede(brand: brand)
  }

  public static func greeting(for date: Date, firstName: String, calendar: Calendar = .current)
    -> String
  {
    let hour = calendar.component(.hour, from: date)
    if hour < afternoonStartHour { return Vocabulary.chatGreetingMorning(firstName: firstName) }
    if hour < eveningStartHour { return Vocabulary.chatGreetingAfternoon(firstName: firstName) }
    return Vocabulary.chatGreetingEvening(firstName: firstName)
  }

  public func refresh(executable: URL) async {
    do {
      suggestions = try await cli.chatSuggestions(executable: executable)
      loadState = .loaded
      needsCLIUpdate = false
    } catch {
      needsCLIUpdate = (error as? AgnesCLIError)?.isCommandUnavailable == true
      suggestions = []
      loadState = .failed
    }
  }

  public func invalidate() {
    suggestions = []
    loadState = .idle
    needsCLIUpdate = false
  }
}

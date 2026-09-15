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

  /// A failure is never rendered as "no suggestions yet" (spec 3.2).
  public var statusText: String? {
    switch loadState {
    case .failed: needsCLIUpdate ? Vocabulary.desktopUpdateCLI : Vocabulary.chatSuggestionsFailed
    case .loaded: suggestions.isEmpty ? Vocabulary.chatSuggestionsEmptyTitle : nil
    case .idle: nil
    }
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

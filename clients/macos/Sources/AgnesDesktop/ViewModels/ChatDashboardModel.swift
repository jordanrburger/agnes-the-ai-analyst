import AgnesCore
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
  /// `ChatEmptyStateView` used to read `Date()` directly at body-evaluation
  /// time, so a window left open across noon or 18:00 kept showing the
  /// earlier greeting until some unrelated state change happened to
  /// re-render it. Held here instead, refreshed every time
  /// `refresh(executable:)` runs — which `RefreshCoordinator` already calls
  /// on the spec 3.9 visibility timer, foreground, and app launch — so the
  /// greeting re-evaluates on the same cadence everything else does, and a
  /// test can inject the clock instead of waiting on the wall one.
  @Published public private(set) var now: Date

  /// Local noon and 18:00 split the three greetings, matching the web.
  static let afternoonStartHour = 12
  static let eveningStartHour = 18

  private let cli: any AgnesCLIProviding
  private let clock: () -> Date

  public init(cli: any AgnesCLIProviding = AgnesCLIClient(), clock: @escaping () -> Date = Date.init) {
    self.cli = cli
    self.clock = clock
    self.now = clock()
  }

  /// Only a `prompt` suggestion this build can send is offered — spec 3.2's
  /// "no suggested actions yet" is about what can actually be shown, not the
  /// raw wire count (a fetch that succeeds with only non-promptable items
  /// must not render a bare "Suggested for you" heading over nothing).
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
  /// line.
  public func statusLede(brand: String) -> String? {
    guard loadState == .loaded, promptableSuggestions.isEmpty else { return nil }
    return Vocabulary.chatSuggestionsEmptyLede(brand: brand)
  }

  public static func isEvening(_ date: Date, calendar: Calendar = .current) -> Bool {
    calendar.component(.hour, from: date) >= eveningStartHour
  }

  public static func greeting(for date: Date, firstName: String, calendar: Calendar = .current)
    -> String
  {
    let hour = calendar.component(.hour, from: date)
    if hour < afternoonStartHour { return Vocabulary.chatGreetingMorning(firstName: firstName) }
    if hour < eveningStartHour { return Vocabulary.chatGreetingAfternoon(firstName: firstName) }
    return Vocabulary.chatGreetingEvening(firstName: firstName)
  }

  /// Spec 3.8's "a typed error from ANY command maps to the signed-out
  /// state" — `LibraryBrowseModel`/`AgentsBrowseModel`/
  /// `ChatsBrowseModel` all forward `isAuthenticationFailure` here;
  /// `ChatDashboardModel` had no such callback at all and swallowed every
  /// error into `loadState = .failed`, so an expired credential showed
  /// "Couldn't load suggestions" with a Retry that would fail forever
  /// instead of the sign-in state.
  public var onAuthenticationFailure: (@MainActor (Error) -> Void)?

  /// Each refresh and each `invalidate()` claims the next number; only the
  /// latest refresh may publish, so suggestions (or an error) fetched for a
  /// previous workspace never land after a workspace change.
  private var latestRefresh = 0

  private struct LoadKey: Equatable {
    let epoch: Int
    let executable: URL
  }

  private let loads = OwnedLoad<LoadKey>()
  private var workspaceEpoch = 0

  public var lastLoadedAt: Date? { loads.lastCompletedAt }

  public func refresh(executable: URL) async {
    await loads.run(loadKey(executable), mode: .replace) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func ensureLoaded(executable: URL) async {
    now = clock()
    await loads.run(
      loadKey(executable), mode: .ensure(maxAge: RefreshCoordinator.visibleRefreshInterval)
    ) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  public func refreshSharingInFlight(executable: URL) async {
    await loads.run(loadKey(executable), mode: .share) { isCurrent in
      await self.performRefresh(executable: executable, isCurrent: isCurrent)
    }
  }

  private func loadKey(_ executable: URL) -> LoadKey {
    LoadKey(epoch: workspaceEpoch, executable: executable)
  }

  private func performRefresh(
    executable: URL, isCurrent: @escaping @MainActor () -> Bool
  ) async -> Bool {
    latestRefresh += 1
    let request = latestRefresh
    now = clock()
    do {
      let fetched = try await cli.chatSuggestions(executable: executable)
      guard request == latestRefresh, isCurrent() else { return false }
      suggestions = fetched
      loadState = .loaded
      needsCLIUpdate = false
      return true
    } catch is CancellationError {
      return false
    } catch {
      guard request == latestRefresh, isCurrent() else { return false }
      needsCLIUpdate = (error as? AgnesCLIError)?.isCommandUnavailable == true
      suggestions = []
      loadState = .failed
      if (error as? AgnesCLIError)?.isAuthenticationFailure == true {
        onAuthenticationFailure?(error)
      }
      return false
    }
  }

  public func cancelLoads() {
    loads.cancel()
  }

  public func invalidate() {
    cancelLoads()
    workspaceEpoch += 1
    latestRefresh += 1
    suggestions = []
    loadState = .idle
    needsCLIUpdate = false
  }
}

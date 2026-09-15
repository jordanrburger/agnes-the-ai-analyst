import Foundation

/// Spec 3.9's rules in one place: what refreshes, when, and what a workspace
/// change invalidates first. Owning them here keeps four screens from each
/// inventing their own timer, and is what lets the currently open
/// conversation be reconciled against a fresh listing regardless of which
/// destination happens to be on screen.
@MainActor
public final class RefreshCoordinator: ObservableObject {
  public enum Reason: Equatable {
    case foreground
    case timer
    case mutation
    case browserReturn
    case workspaceChanged
  }

  /// Spec 3.9: "on a timer while visible (interval a named constant,
  /// default 60 s)".
  public static let visibleRefreshInterval: TimeInterval = 60

  private let account: AccountModel
  private let library: LibraryBrowseModel
  private let agents: AgentsBrowseModel
  private let chats: ChatsBrowseModel
  private let dashboard: ChatDashboardModel
  private let chat: ChatModel
  private var timerTask: Task<Void, Never>?
  /// Set by `attach()`'s `onWorkspaceChanged` handler the instant a change is
  /// observed — the actual cache drop is deferred to the next `refreshAll`
  /// call so it happens as that call's very first step, never mid-flight
  /// against whichever refresh happens to be running when the change lands.
  private var pendingInvalidation = false
  /// The last executable any `refreshAll` was given — what a mutation fired
  /// from a screen's own callback (which knows nothing about the current
  /// executable) refreshes against.
  private var lastExecutable: URL?

  public init(
    account: AccountModel, library: LibraryBrowseModel, agents: AgentsBrowseModel,
    chats: ChatsBrowseModel, dashboard: ChatDashboardModel, chat: ChatModel
  ) {
    self.account = account
    self.library = library
    self.agents = agents
    self.chats = chats
    self.dashboard = dashboard
    self.chat = chat
  }

  /// Subscribes to every callback spec 3.9 depends on. A workspace change
  /// marks every cache for invalidation, which the next refresh performs
  /// BEFORE it fetches; a Library membership mutation refreshes everything
  /// so the rail's counts and the dashboard's suggestions never lag (Task 4
  /// review, Minor 10); a delete/rename on the Chats page reconciles the
  /// currently open conversation immediately, without waiting for the next
  /// scheduled refresh.
  public func attach() {
    account.onWorkspaceChanged = { [weak self] _ in
      self?.pendingInvalidation = true
    }
    library.onMembershipChanged = { [weak self] in
      guard let self else { return }
      Task { await self.refreshAll(reason: .mutation, executable: self.lastExecutable) }
    }
    chats.onConversationDeleted = { [weak self] id in
      guard let self else { return }
      let remaining = self.chat.conversations.filter { $0.id != id }
      self.chat.conversations = remaining
      self.chat.reconcileSelectedConversation(with: remaining)
    }
    chats.onConversationRenamed = { [weak self] row in
      guard let self else { return }
      var updated = self.chat.conversations
      if let index = updated.firstIndex(where: { $0.id == row.id }) {
        updated[index] = row
      } else {
        updated.insert(row, at: 0)
      }
      self.chat.conversations = updated
      self.chat.reconcileSelectedConversation(with: updated)
    }
  }

  /// Starts the visible-while-active timer; a no-op if one is already
  /// running (the caller is expected to `stopTimer()` first if it wants to
  /// restart with a different executable).
  public func startTimer(executable: URL?) {
    stopTimer()
    timerTask = Task { [weak self] in
      while !Task.isCancelled {
        try? await Task.sleep(
          nanoseconds: UInt64(Self.visibleRefreshInterval * 1_000_000_000))
        guard !Task.isCancelled else { return }
        await self?.refreshAll(reason: .timer, executable: executable)
      }
    }
  }

  /// Stops the timer; called whenever the window is no longer visible.
  public func stopTimer() {
    timerTask?.cancel()
    timerTask = nil
  }

  /// Drops every cached list — called as `refreshAll`'s first step on a
  /// workspace change, and available directly for a caller (a test, or a
  /// future explicit "sign out") that needs the drop without a refresh
  /// alongside it.
  public func invalidateCaches() {
    library.invalidate()
    agents.invalidate()
    chats.invalidate()
    dashboard.invalidate()
    chat.invalidateTrust()
  }

  /// Spec 3.9's one refresh path. A workspace change (or one observed since
  /// the last call, via `attach()`'s handler) drops every cache BEFORE
  /// anything is fetched; the currently selected conversation is then
  /// reconciled against the freshly listed rows once `chat.conversations`
  /// itself has been refreshed.
  public func refreshAll(reason: Reason, executable: URL?) async {
    if pendingInvalidation || reason == .workspaceChanged {
      pendingInvalidation = false
      invalidateCaches()
    }
    guard let executable else { return }
    lastExecutable = executable
    await account.refresh(executable: executable)
    await chat.refreshConversations()
    chat.reconcileSelectedConversation(with: chat.conversations)
    await dashboard.refresh(executable: executable)
    await library.refresh(executable: executable)
    if AppModel.Destination.agents.isVisible(for: account.identity) {
      await agents.refresh(executable: executable)
    }
    await chats.refresh(executable: executable)
  }
}

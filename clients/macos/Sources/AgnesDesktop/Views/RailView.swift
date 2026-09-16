import SwiftUI

/// The rail's two conversation lists (spec 3.1 item 4). Pure functions so
/// the ordering and the cap are testable without a view.
enum RailModel {
  /// The web's `RAIL_RECENT_LIMIT` — `app/web/static/js/rail_history.js:71`,
  /// mirrored at `app/web/static/js/chat.js:2115`. (Review round 1,
  /// Important 1: this was pinned at 8, which is neither web source.)
  static let recentLimit = 5

  static func pinned(from rows: [ConversationRow]) -> [ConversationRow] {
    rows.filter { $0.pinned == true && $0.archived != true }
  }

  static func recent(from rows: [ConversationRow], limit: Int) -> [ConversationRow] {
    precondition(limit > 0, "recent(limit:) must be positive, got \(limit)")
    return Array(rows.filter { $0.pinned != true && $0.archived != true }.prefix(limit))
  }

  /// Spec 3.1 item 7 / `_app_rail.html:845`: the onboarding card is gated on
  /// a chat grant and an incomplete journey — `started` plays no part (review
  /// round 1, Important 2 corrects the prior `journey.started` requirement,
  /// which hid the card from the one caller who most needs it: 0 of N done).
  static func showsOnboardingCard(canChat: Bool, journey: AccountJourney?) -> Bool {
    guard canChat, let journey else { return false }
    return !journey.isComplete
  }

  /// `_app_rail.html:964`: `{% if _journey.done %}Continue setup{% else %}Set
  /// up {{ brand }}{% endif %}` — "done" is `completed_steps > 0`.
  static func onboardingTitle(completedSteps: Int, brand: String) -> String {
    completedSteps > 0 ? Vocabulary.railContinueSetup : Vocabulary.railSetUp(brand: brand)
  }
}

/// The web's rail (spec 3.1): brand row, search, New chat, Pinned/Recent
/// conversation lists (collapsing to a single Chats icon), Library, Agents
/// (gated), and a foot with the browser jump, the onboarding card and the
/// user card + menu.
struct RailView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  @ObservedObject var coordinator: RefreshCoordinator
  @State private var isSearchPresented = false

  private var identity: AccountIdentity? { account.identity }
  private var width: CGFloat {
    app.isRailCollapsed ? AgnesTheme.railCollapsedWidth : AgnesTheme.railWidth
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      brandRow
      // Review round 1, Minor 7: the web keeps global search reachable for
      // every rail width (`_app_rail.html:265-286`, outside the `can_chat`
      // zone); a collapsed rail gets an icon button that opens the same
      // popover instead of losing the affordance.
      if app.isRailCollapsed {
        collapsedSearchButton
      } else {
        searchField
      }
      // The web wraps New chat, the conversation lists and Chats/"View all
      // chats" in one `{% if can_chat %}` zone (_app_rail.html) — a caller
      // without a chat grant never sees it.
      if AppModel.Destination.chat.isVisible(for: identity) {
        newChatRow
        if app.isRailCollapsed {
          railRow(.chats)
        } else {
          conversationLists
          railRow(.chats)
        }
      }
      railRow(.library)
      if AppModel.Destination.agents.isVisible(for: identity) {
        railRow(.agents)
      }
      Spacer(minLength: AgnesTheme.spacing)
      railFoot
    }
    .frame(width: width, alignment: .leading)
    .frame(maxHeight: .infinity)
    .background(AgnesTheme.surface)
    .task {
      // Review round 1, Minor 9: the rail renders no agent data (that moved
      // to the chat screen's own picker with finding 3) — refreshing it here
      // was a leftover from when the rail raised the agent-picker popover.
      //
      // Deferred wave, B2: this used to call `chat.refreshConversations()`
      // directly, bypassing `RefreshCoordinator`'s coalescing entirely — a
      // duplicate fetch on top of `ContentView`'s own launch sweep, and one
      // that skipped the signed-out guard and `lastExecutable` bookkeeping
      // every other refresh path gets. Routed through the same coordinator
      // `ContentView` already owns.
      await coordinator.refreshAll(reason: .foreground, executable: app.executableURL)
    }
  }

  private var brandRow: some View {
    HStack(spacing: AgnesTheme.compactSpacing) {
      AgnesTheme.mark.resizable().scaledToFit().frame(width: 28, height: 28)
      if !app.isRailCollapsed {
        Text(identity?.brand.name ?? Vocabulary.brandDefaultName)
          .font(AgnesTheme.font(size: 16, weight: .bold, relativeTo: .headline))
          .foregroundStyle(AgnesTheme.text)
        Spacer(minLength: 0)
      }
      Button {
        app.isRailCollapsed.toggle()
      } label: {
        Image(systemName: "sidebar.leading")
      }
      .buttonStyle(.plain)
      .keyboardShortcut("\\", modifiers: .command)
      .accessibilityLabel(Vocabulary.railCollapseToggle)
    }
    .padding(.horizontal, AgnesTheme.compactSpacing)
    .padding(.vertical, AgnesTheme.spacing)
  }

  private var searchField: some View {
    TextField(Vocabulary.railSearchPlaceholder, text: $app.railSearchTerm)
      .textFieldStyle(.roundedBorder)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .onSubmit {
        guard let executable = app.executableURL else { return }
        isSearchPresented = true
        Task { await app.runSearch(executable: executable) }
      }
      .popover(isPresented: $isSearchPresented, arrowEdge: .trailing) {
        SearchPopoverView(app: app, account: account)
      }
  }

  private var collapsedSearchButton: some View {
    Button {
      isSearchPresented = true
    } label: {
      railLabel(systemImage: "magnifyingglass", title: Vocabulary.railSearchPlaceholder)
    }
    .buttonStyle(.plain)
    .popover(isPresented: $isSearchPresented, arrowEdge: .trailing) {
      SearchPopoverView(app: app, account: account)
        // The rail's own search field never expanded (it is hidden while
        // collapsed), so the popover carries its own — the term still lives
        // on `app.railSearchTerm`, shared with the expanded field.
        .safeAreaInset(edge: .top) { collapsedSearchField }
    }
  }

  private var collapsedSearchField: some View {
    TextField(Vocabulary.railSearchPlaceholder, text: $app.railSearchTerm)
      .textFieldStyle(.roundedBorder)
      .padding(AgnesTheme.compactSpacing)
      .onSubmit {
        guard let executable = app.executableURL else { return }
        Task { await app.runSearch(executable: executable) }
      }
  }

  /// Spec 3.2: "New chat" lands on the empty chat state (review round 1,
  /// Important 3) — it no longer raises a rail-level agent picker.
  ///
  /// Fix round 1, I4: `.chat` is one of the four `AppModel.Destination`
  /// cases (it is what Cmd+1 selects, below), so it now reports selection
  /// the same way its three `railRow` siblings do — both the announced
  /// `.isSelected` trait and the same highlighted background — instead of
  /// silently defaulting to unselected.
  private var newChatRow: some View {
    let isSelected = app.selectedDestination == .chat
    return Button {
      app.selectedDestination = .chat
      Task { await chat.beginNewConversation() }
    } label: {
      railLabel(
        systemImage: AppModel.Destination.chat.systemImage, title: Vocabulary.railNewChat,
        isSelected: isSelected)
    }
    .buttonStyle(.plain)
    .background(
      isSelected ? AgnesTheme.actionTint : .clear,
      in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
  }

  @ViewBuilder
  private var conversationLists: some View {
    let rows = chat.conversations
    let pinned = RailModel.pinned(from: rows)
    if !pinned.isEmpty {
      railSectionHeading(Vocabulary.railPinned)
      ForEach(pinned) { conversationRow($0) }
    }
    railSectionHeading(Vocabulary.railRecent)
    let recent = RailModel.recent(from: rows, limit: RailModel.recentLimit)
    if let error = chat.conversationsError {
      Text(Vocabulary.railConversationsError)
        .font(.caption)
        .foregroundStyle(.orange)
        .padding(.horizontal, AgnesTheme.compactSpacing)
        .help(error)
    } else if recent.isEmpty {
      Text(Vocabulary.railNoConversations)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
        .padding(.horizontal, AgnesTheme.compactSpacing)
    } else {
      ForEach(recent) { conversationRow($0) }
    }
  }

  private func conversationRow(_ row: ConversationRow) -> some View {
    Button {
      app.selectedDestination = .chat
      Task { await chat.select(conversationID: row.id) }
    } label: {
      Text(row.displayTitle)
        .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
        .lineLimit(1)
        .frame(maxWidth: .infinity, alignment: .leading)
        .frame(height: AgnesTheme.railRowHeight)
        .padding(.horizontal, AgnesTheme.compactSpacing)
        .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .background(
      row.id == chat.selectedConversationID ? AgnesTheme.actionTint : .clear,
      in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
  }

  private func railSectionHeading(_ text: String) -> some View {
    Text(text)
      .font(.caption.weight(.semibold))
      .foregroundStyle(AgnesTheme.textMuted)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .padding(.top, AgnesTheme.compactSpacing)
  }

  /// `.chats`'s row is the collapsed rail's single "Chats" entry point to
  /// the conversation lists (spec 3.1 item 4); expanded, the same
  /// destination is the "View all chats" row that closes the lists. The
  /// accessible label always says which one it currently is.
  ///
  /// Deferred wave, B9 (Task 11 review, Minor 7): Cmd+1…Cmd+4 no longer
  /// attach here (or to `newChatRow`) as a per-button `.keyboardShortcut` —
  /// that made them disappear whenever a destination's row was hidden
  /// (correctly, since a hidden button binds no shortcut), undiscoverable
  /// (never listed in the menu bar), and live behind a presented sheet with
  /// no way to suspend them. `AgnesDesktopApp`'s `.commands` now owns them
  /// as an app-wide `CommandGroup`, gated on the same
  /// `AppModel.Destination.isVisible(for:)` this rail already uses.
  private func railRow(_ destination: AppModel.Destination) -> some View {
    let collapsedTitle = destination == .chats ? Vocabulary.railChats : destination.title
    let isSelected = app.selectedDestination == destination
    return Button {
      app.selectedDestination = destination
    } label: {
      railLabel(
        systemImage: destination.systemImage, title: destination.title,
        collapsedTitle: collapsedTitle, isSelected: isSelected)
    }
    .buttonStyle(.plain)
    .background(
      isSelected ? AgnesTheme.actionTint : .clear,
      in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
  }

  private func railLabel(
    systemImage: String, title: String, collapsedTitle: String? = nil, isSelected: Bool = false
  )
    -> some View
  {
    HStack(spacing: AgnesTheme.compactSpacing) {
      Image(systemName: systemImage).frame(width: 18)
      if !app.isRailCollapsed {
        Text(title).font(AgnesTheme.font(size: 13, weight: .medium, relativeTo: .body))
        Spacer(minLength: 0)
      }
    }
    .foregroundStyle(AgnesTheme.text)
    .frame(height: AgnesTheme.railRowHeight)
    .padding(.horizontal, AgnesTheme.compactSpacing)
    .contentShape(Rectangle())
    .accessibilityLabel(app.isRailCollapsed ? (collapsedTitle ?? title) : title)
    .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
  }

  @ViewBuilder
  private var railFoot: some View {
    let brand = identity?.brand.name ?? Vocabulary.brandDefaultName

    Button {
      WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.howItWorksConnect)
    } label: {
      railLabel(
        systemImage: "arrow.up.forward.app", title: Vocabulary.railTakeToYourTools(brand: brand))
    }
    .buttonStyle(.plain)

    // Review round 1, Important 2: gated on a chat grant and an incomplete
    // journey only — `started` plays no part (the web shows this to a
    // brand-new caller at 0 of N steps too).
    if RailModel.showsOnboardingCard(
      canChat: AppModel.Destination.chat.isVisible(for: identity), journey: identity?.journey),
      let journey = identity?.journey
    {
      let title = RailModel.onboardingTitle(completedSteps: journey.completedSteps, brand: brand)
      Button {
        WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.howItWorks)
      } label: {
        HStack(spacing: AgnesTheme.compactSpacing) {
          ProgressView(value: journey.progress).progressViewStyle(.circular).controlSize(.small)
          if !app.isRailCollapsed {
            Text(title)
              .font(AgnesTheme.font(size: 13, weight: .medium, relativeTo: .body))
          }
        }
        .frame(height: AgnesTheme.railRowHeight)
        .padding(.horizontal, AgnesTheme.compactSpacing)
        .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
      .accessibilityLabel(title)
    }

    UserMenuView(app: app, account: account)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .padding(.bottom, AgnesTheme.spacing)
  }
}

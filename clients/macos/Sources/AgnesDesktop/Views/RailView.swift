import AgnesCore
import SwiftUI

/// The rail's two conversation lists (spec 3.1 item 4). Pure functions so
/// the ordering and the cap are testable without a view.
enum RailModel {
  /// The web's `RAIL_RECENT_LIMIT` — `app/web/static/js/rail_history.js:71`,
  /// mirrored at `app/web/static/js/chat.js:2115`. (this was pinned at 8,
  /// which is neither web source.)
  static let recentLimit = 5

  static func pinned(from rows: [ConversationRow]) -> [ConversationRow] {
    rows.filter { $0.pinned == true && $0.archived != true }
  }

  static func recent(from rows: [ConversationRow], limit: Int) -> [ConversationRow] {
    precondition(limit > 0, "recent(limit:) must be positive, got \(limit)")
    return Array(rows.filter { $0.pinned != true && $0.archived != true }.prefix(limit))
  }

  /// Spec 3.1 item 7 / `_app_rail.html:845`: the onboarding card is gated on
  /// a chat grant and an incomplete journey — `started` plays no part (this
  /// corrects the prior `journey.started` requirement,
  /// which hid the card from the one caller who most needs it: 0 of N done).
  static func showsOnboardingCard(canChat: Bool, journey: AccountJourney?) -> Bool {
    guard canChat, let journey else { return false }
    return !journey.isComplete
  }

  /// `chat_onboarding.js:715-722` (`updateGetStartedIndicator`): the title
  /// is "Getting started" unconditionally, regardless of progress. It used
  /// to flip between "Set up {brand}" and "Continue setup" — dropped
  /// because it read one word away from the separate admin "Finish setup"
  /// instance card shown in the same slot.
  static let onboardingTitle = Vocabulary.railGettingStarted
}

struct RailView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  @ObservedObject var coordinator: RefreshCoordinator
  @ObservedObject var agentConversations: AgentConversationsModel
  @ObservedObject var inbox: InboxModel
  @ObservedObject var artifacts: ArtifactsModel
  @ObservedObject var channels: ChannelsModel
  @ObservedObject var channel: ChannelModel
  @Environment(\.openWindow) private var openWindow
  @State private var isAddingServer = false

  private var identity: AccountIdentity? { account.identity }
  private var isCollapsed: Bool { app.isRailCollapsed }
  private var width: CGFloat {
    isCollapsed ? AgnesTheme.railCollapsedWidth : AgnesTheme.railWidth
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      brandRow
      ScrollView {
        VStack(alignment: .leading, spacing: 2) {
          if isCollapsed { collapsedSearchRow }
          ForEach(
            RailLayout.primary(
              for: identity, inboxAvailability: inbox.availability,
              artifacts: artifacts.availability)
          ) { item in
            primaryRow(item)
            if item.target == .newChat, account.state == .unknown, !isCollapsed {
              RailSkeletonRows(count: 3)
            }
          }
          ForEach(RailLayout.sections(for: identity, accountPending: account.state == .unknown)) {
            section in
            switch section {
            case .agents:
              if !isCollapsed {
                AgentRailSection(
                  model: agentConversations, app: app, chat: chat, account: account,
                  topicsEnabled: identity?.features.state(.canAgentTopics) != .off)
              }
            case .channels:
              if !isCollapsed {
                ChannelRailSection(model: channels, channel: channel, app: app, account: account)
              }
            case .chats: chatsSection
            }
          }
          if app.isDeveloperModeEnabled {
            expertSection
          }
        }
        .padding(.horizontal, AgnesTheme.compactSpacing)
        .padding(.bottom, AgnesTheme.compactSpacing)
      }
      railFoot
    }
    .frame(width: width, alignment: .leading)
    .frame(maxHeight: .infinity)
    .background(AgnesTheme.surface)
    .task {
      await coordinator.refreshAll(reason: .foreground, executable: app.executableURL)
    }
  }

  private var brandRow: some View {
    HStack(spacing: AgnesTheme.compactSpacing) {
      Button {
        if isCollapsed { app.isRailCollapsed = false }
      } label: {
        AgnesTheme.mark.resizable().scaledToFit()
          .frame(width: AgnesTheme.railOrbSize, height: AgnesTheme.railOrbSize)
      }
      .buttonStyle(.plain)
      .accessibilityLabel(identity?.brand.name ?? Vocabulary.brandDefaultName)
      if !isCollapsed {
        if account.supportsServers {
          ServerSwitcherMenu(account: account, executable: app.executableURL, isAddingServer: $isAddingServer) {
            brandLabel
          }
        } else {
          brandLabel
        }
        Spacer(minLength: 0)
        searchButton
        collapseButton
      }
    }
    .padding(.horizontal, isCollapsed ? 13 : 12)
    .padding(.vertical, 12)
    .sheet(isPresented: $isAddingServer) {
      AddServerSheet(account: account, executable: app.executableURL, isPresented: $isAddingServer)
    }
  }

  private var brandLabel: some View {
    VStack(alignment: .leading, spacing: 1) {
      Text(identity?.brand.name ?? Vocabulary.brandDefaultName)
        .font(AgnesTheme.font(size: 15, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
        .lineLimit(1)
      if let host = account.activeServerHost ?? account.instanceHost {
        Text(host)
          .font(AgnesTheme.font(size: 11.5))
          .foregroundStyle(AgnesTheme.textMuted)
          .lineLimit(1)
          .truncationMode(.middle)
      }
    }
  }

  private var collapseButton: some View {
    Button {
      app.isRailCollapsed.toggle()
    } label: {
      Image(systemName: "sidebar.left")
        .foregroundStyle(AgnesTheme.textSecondary)
        .frame(width: 24, height: 24)
        .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .keyboardShortcut("\\", modifiers: .command)
    .help(Vocabulary.railCollapseToggle)
    .accessibilityLabel(Vocabulary.railCollapseToggle)
  }

  private var searchButton: some View {
    Button {
      app.isRailSearchPresented = true
    } label: {
      Image(systemName: "magnifyingglass")
        .foregroundStyle(AgnesTheme.textSecondary)
        .frame(width: 24, height: 24)
        .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .help(Vocabulary.railSearch)
    .accessibilityLabel(Vocabulary.railSearch)
    .popover(isPresented: searchPresented(when: !isCollapsed), arrowEdge: .trailing) {
      searchPopover
    }
  }

  private var collapsedSearchRow: some View {
    Button {
      app.isRailSearchPresented = true
    } label: {
      rowLabel(
        systemImage: "magnifyingglass", title: Vocabulary.railSearch, isSelected: false,
        opensInBrowser: false)
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: false)
    .popover(isPresented: searchPresented(when: isCollapsed), arrowEdge: .trailing) {
      searchPopover
    }
  }

  private func searchPresented(when anchored: Bool) -> Binding<Bool> {
    Binding(
      get: { anchored && app.isRailSearchPresented },
      set: { app.isRailSearchPresented = $0 })
  }

  private var searchPopover: some View {
    SearchPopoverView(app: app, account: account)
      .safeAreaInset(edge: .top) {
        TextField(Vocabulary.railSearchPlaceholder, text: $app.railSearchTerm)
          .textFieldStyle(.roundedBorder)
          .padding(AgnesTheme.compactSpacing)
          .onSubmit {
            guard let executable = app.executableURL else { return }
            Task { await app.runSearch(executable: executable) }
          }
      }
  }

  private func isSelected(_ item: RailItem) -> Bool {
    switch item.target {
    case .newChat: app.selectedDestination == .chat && chat.selectedConversationID == nil
    case .native(let destination): app.selectedDestination == destination
    case .browser: false
    }
  }

  private func primaryRow(_ item: RailItem) -> some View {
    let selected = isSelected(item)
    return Button {
      activate(item)
    } label: {
      rowLabel(
        systemImage: item.systemImage, title: item.title, isSelected: selected,
        opensInBrowser: item.opensInBrowser, badge: badge(for: item))
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: selected)
    .help(item.hint ?? (item.opensInBrowser ? Vocabulary.opensInYourBrowser : item.title))
  }

  private func badge(for item: RailItem) -> RailBadge? {
    guard item.id == RailLayout.inboxItemID, case .native = item.target, let counts = inbox.counts
    else { return nil }
    return RailBadge(count: counts.needsYou, hasUpdates: counts.updatesUnread > 0)
  }

  private func activate(_ item: RailItem) {
    switch item.target {
    case .newChat:
      app.selectedDestination = .chat
      Task { await chat.beginNewConversation() }
    case .native(let destination):
      if destination == .artifacts, app.selectedDestination == .artifacts { app.artifactsHomeRequested?() }
      app.selectedDestination = destination
    case .browser(let path):
      WebLinkOpener.open(webUrl: account.webUrl, path: path)
    }
  }

  @ViewBuilder
  private var chatsSection: some View {
    if isCollapsed {
      let selected = app.selectedDestination == .chats
      Button {
        app.selectedDestination = .chats
      } label: {
        rowLabel(
          systemImage: AppModel.Destination.chats.systemImage, title: Vocabulary.railChats,
          isSelected: selected, opensInBrowser: false)
      }
      .buttonStyle(.plain)
      .agnesRowHighlight(isSelected: selected)
    } else {
      sectionHeading(Vocabulary.railChatsHeading)
      let rows = chat.conversations
      let pinned = RailModel.pinned(from: rows)
      if !pinned.isEmpty {
        ForEach(pinned) { conversationRow($0) }
        Divider().overlay(AgnesTheme.divider).padding(.vertical, 4)
      }
      let recent = RailModel.recent(from: rows, limit: RailModel.recentLimit)
      switch RailSectionPhase.resolve(
        hasRows: !recent.isEmpty || !pinned.isEmpty, hasLoaded: chat.hasListedConversations,
        failed: chat.conversationsError != nil, unavailable: false)
      {
      case .loading:
        RailSkeletonRows(count: 3)
      case .failed:
        Text(Vocabulary.railConversationsError)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
          .padding(.horizontal, AgnesTheme.compactSpacing)
          .help(chat.conversationsError ?? "")
      case .hidden:
        Text(Vocabulary.railNoConversations)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
          .padding(.horizontal, AgnesTheme.compactSpacing)
      case .rows:
        ForEach(recent) { conversationRow($0) }
      }
      viewAllChatsRow
    }
  }

  private var viewAllChatsRow: some View {
    let selected = app.selectedDestination == .chats
    return Button {
      app.selectedDestination = .chats
    } label: {
      Text(Vocabulary.railViewAllChats)
        .font(selected ? AgnesTheme.railRowSelectedFont : AgnesTheme.metaFont)
        .foregroundStyle(selected ? AgnesTheme.selectedInk : AgnesTheme.textMuted)
        .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
        .padding(.horizontal, AgnesTheme.compactSpacing)
        .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: selected)
    .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
  }

  private func conversationRow(_ row: ConversationRow) -> some View {
    let selected = app.selectedDestination == .chat && row.id == chat.selectedConversationID
    return Button {
      app.selectedDestination = .chat
      Task { await chat.select(conversationID: row.id) }
    } label: {
      Text(row.displayTitle)
        .font(selected ? AgnesTheme.railRowSelectedFont : AgnesTheme.bodyFont)
        .foregroundStyle(selected ? AgnesTheme.selectedInk : AgnesTheme.text)
        .lineLimit(1)
        .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
        .padding(.horizontal, AgnesTheme.compactSpacing)
        .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: selected)
    .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
  }

  @ViewBuilder
  private var expertSection: some View {
    if !isCollapsed {
      sectionHeading(Vocabulary.desktopDeveloper)
    }
    Button {
      openWindow(id: AgnesWindowMetrics.expertWindowID)
    } label: {
      rowLabel(
        systemImage: "stethoscope", title: Vocabulary.desktopExpertTools, isSelected: false,
        opensInBrowser: false)
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: false)
  }

  private func sectionHeading(_ text: String) -> some View {
    Text(text)
      .agnesSectionLabel()
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .padding(.top, AgnesTheme.spacing)
      .padding(.bottom, 4)
  }

  private func rowLabel(
    systemImage: String, title: String, isSelected: Bool, opensInBrowser: Bool,
    badge: RailBadge? = nil
  ) -> some View {
    HStack(spacing: 10) {
      Image(systemName: systemImage)
        .font(AgnesTheme.font(size: 14))
        .frame(width: 18)
        .overlay(alignment: .topTrailing) {
          if isCollapsed, let badge, badge.isVisible {
            Circle().fill(AgnesTheme.assistant).frame(width: 7, height: 7).offset(x: 3, y: -2)
          }
        }
      if !isCollapsed {
        Text(title)
          .font(isSelected ? AgnesTheme.railRowSelectedFont : AgnesTheme.railRowFont)
          .lineLimit(1)
        Spacer(minLength: 0)
        if let badge {
          RailBadgeView(badge: badge)
        }
        if opensInBrowser {
          Image(systemName: "arrow.up.right")
            .font(AgnesTheme.font(size: 10, weight: .semibold))
            .foregroundStyle(AgnesTheme.textMuted)
        }
      }
    }
    .foregroundStyle(isSelected ? AgnesTheme.selectedInk : AgnesTheme.text)
    .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
    .padding(.horizontal, AgnesTheme.compactSpacing)
    .contentShape(Rectangle())
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(badge.map { Vocabulary.railBadgeAccessibility(title: title, detail: $0.accessibilityText) } ?? title)
    .accessibilityHint(opensInBrowser ? Vocabulary.opensInYourBrowser : "")
    .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
  }

  private var railFoot: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
      if RailModel.showsOnboardingCard(
        canChat: AppModel.Destination.chat.isVisible(for: identity), journey: identity?.journey),
        let journey = identity?.journey
      {
        onboardingCard(journey)
      }
      Divider().overlay(AgnesTheme.divider)
      UserMenuView(app: app, account: account)
    }
    .padding(AgnesTheme.compactSpacing)
  }

  private func onboardingCard(_ journey: AccountJourney) -> some View {
    let title = RailModel.onboardingTitle
    return Button {
      WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.howItWorks)
    } label: {
      HStack(spacing: AgnesTheme.compactSpacing) {
        ProgressView(value: journey.progress).progressViewStyle(.circular).controlSize(.small)
        if !isCollapsed {
          Text(title)
            .font(AgnesTheme.railRowFont)
            .foregroundStyle(AgnesTheme.text)
          Spacer(minLength: 0)
        }
      }
      .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .padding(.vertical, 4)
      .background(
        AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius)
      )
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .accessibilityLabel(title)
  }
}

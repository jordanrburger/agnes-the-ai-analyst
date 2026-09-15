import SwiftUI

/// The rail's two conversation lists (spec 3.1 item 4). Pure functions so
/// the ordering and the cap are testable without a view.
enum RailModel {
  /// The web's `RAIL_RECENT_LIMIT`.
  static let recentLimit = 8

  static func pinned(from rows: [ConversationRow]) -> [ConversationRow] {
    rows.filter { $0.pinned == true && $0.archived != true }
  }

  static func recent(from rows: [ConversationRow], limit: Int) -> [ConversationRow] {
    precondition(limit > 0, "recent(limit:) must be positive, got \(limit)")
    return Array(rows.filter { $0.pinned != true && $0.archived != true }.prefix(limit))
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
  @State private var isSearchPresented = false

  private var identity: AccountIdentity? { account.identity }
  private var width: CGFloat {
    app.isRailCollapsed ? AgnesTheme.railCollapsedWidth : AgnesTheme.railWidth
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      brandRow
      if !app.isRailCollapsed {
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
      await chat.refreshConversations()
      await chat.refreshAgents()
    }
  }

  private var brandRow: some View {
    HStack(spacing: AgnesTheme.compactSpacing) {
      AgnesTheme.mark.resizable().scaledToFit().frame(width: 28, height: 28)
      if !app.isRailCollapsed {
        Text(identity?.brand.name ?? Vocabulary.brandDefaultName)
          .font(.system(size: 16, weight: .bold))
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

  private var newChatRow: some View {
    Button {
      app.selectedDestination = .chat
      chat.isAgentPickerPresented = true
    } label: {
      railLabel(systemImage: AppModel.Destination.chat.systemImage, title: Vocabulary.railNewChat)
    }
    .buttonStyle(.plain)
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
        .font(.system(size: 13))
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
  private func railRow(_ destination: AppModel.Destination) -> some View {
    let collapsedTitle = destination == .chats ? Vocabulary.railChats : destination.title
    return Button {
      app.selectedDestination = destination
    } label: {
      railLabel(
        systemImage: destination.systemImage, title: destination.title,
        collapsedTitle: collapsedTitle)
    }
    .buttonStyle(.plain)
    .background(
      app.selectedDestination == destination ? AgnesTheme.actionTint : .clear,
      in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
  }

  private func railLabel(systemImage: String, title: String, collapsedTitle: String? = nil)
    -> some View
  {
    HStack(spacing: AgnesTheme.compactSpacing) {
      Image(systemName: systemImage).frame(width: 18)
      if !app.isRailCollapsed {
        Text(title).font(.system(size: 13, weight: .medium))
        Spacer(minLength: 0)
      }
    }
    .foregroundStyle(AgnesTheme.text)
    .frame(height: AgnesTheme.railRowHeight)
    .padding(.horizontal, AgnesTheme.compactSpacing)
    .contentShape(Rectangle())
    .accessibilityLabel(app.isRailCollapsed ? (collapsedTitle ?? title) : title)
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

    // Spec ruling: the onboarding card shows only when the journey has
    // started and has steps left to complete.
    if let journey = identity?.journey, journey.started, !journey.isComplete {
      Button {
        WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.howItWorks)
      } label: {
        HStack(spacing: AgnesTheme.compactSpacing) {
          ProgressView(value: journey.progress).progressViewStyle(.circular).controlSize(.small)
          if !app.isRailCollapsed {
            Text(Vocabulary.railContinueSetup)
              .font(.system(size: 13, weight: .medium))
          }
        }
        .frame(height: AgnesTheme.railRowHeight)
        .padding(.horizontal, AgnesTheme.compactSpacing)
        .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
      .accessibilityLabel(Vocabulary.railContinueSetup)
    }

    UserMenuView(app: app, account: account)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .padding(.bottom, AgnesTheme.spacing)
  }
}

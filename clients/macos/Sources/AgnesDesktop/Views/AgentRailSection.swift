import SwiftUI

struct RailBadge: Equatable {
  let count: Int
  let hasUpdates: Bool

  var isVisible: Bool { count > 0 || hasUpdates }

  var accessibilityText: String {
    count > 0 ? Vocabulary.railBadgeNeedsYou(count: count) : Vocabulary.railBadgeUpdates
  }
}

struct RailBadgeView: View {
  let badge: RailBadge

  var body: some View {
    HStack(spacing: 4) {
      if badge.count > 0 {
        Text(badge.count > 99 ? Vocabulary.railBadgeOverflow : String(badge.count))
          .font(AgnesTheme.font(size: 11, weight: .semibold))
          .foregroundStyle(AgnesTheme.actionInk)
          .padding(.horizontal, 6)
          .padding(.vertical, 1)
          .background(AgnesTheme.actionFill, in: Capsule())
      }
      if badge.hasUpdates {
        UnreadDot()
      }
    }
  }
}

struct UnreadDot: View {
  var body: some View {
    Circle()
      .fill(AgnesTheme.assistant)
      .frame(width: 7, height: 7)
      .accessibilityHidden(true)
  }
}

enum TopicSheet: Identifiable, Equatable {
  case new(agentSlug: String, agentName: String)
  case rename(topicID: String, title: String)
  case all(AgentConversationRow)

  var id: String {
    switch self {
    case .new(let slug, _): "new-\(slug)"
    case .rename(let id, _): "rename-\(id)"
    case .all(let row): "all-\(row.agentID)"
    }
  }
}

struct AgentRailSection: View {
  @ObservedObject var model: AgentConversationsModel
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  let topicsEnabled: Bool

  @State private var sheet: TopicSheet?

  var body: some View {
    if model.isVisible {
      VStack(alignment: .leading, spacing: 2) {
        Text(Vocabulary.railAgents)
          .agnesSectionLabel()
          .padding(.horizontal, AgnesTheme.compactSpacing)
          .padding(.top, AgnesTheme.spacing)
          .padding(.bottom, 4)
        content
      }
      .sheet(item: $sheet) { sheet in
        sheetContent(sheet)
      }
    }
  }

  @ViewBuilder
  private var content: some View {
    if model.availability == .needsUpdate {
      note(Vocabulary.desktopUpdateCLI)
    } else if model.rows.isEmpty, let error = model.errorMessage {
      note(Vocabulary.railAgentConversationsError).help(error)
    } else if model.rows.isEmpty, model.hasLoaded {
      Button {
        openAgentsPage()
      } label: {
        Text(Vocabulary.railNoAgentConversations)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
          .multilineTextAlignment(.leading)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(.horizontal, AgnesTheme.compactSpacing)
          .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
    } else {
      ForEach(model.rows) { row in
        agentRow(row)
        if topicsEnabled, model.expandedAgentIDs.contains(row.agentID) {
          ForEach(row.topics) { topic in
            topicRow(topic, agent: row)
          }
          allTopicsRow(row)
        }
      }
      if let error = model.mutationError {
        note(error)
      }
    }
  }

  private func note(_ text: String) -> some View {
    Text(text)
      .font(AgnesTheme.metaFont)
      .foregroundStyle(AgnesTheme.textMuted)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .fixedSize(horizontal: false, vertical: true)
  }

  private func isSelected(_ sessionID: String?) -> Bool {
    guard let sessionID else { return false }
    return app.selectedDestination == .chat && chat.selectedConversationID == sessionID
  }

  private func agentRow(_ row: AgentConversationRow) -> some View {
    let selected = isSelected(row.sessionID)
    let expanded = model.expandedAgentIDs.contains(row.agentID)
    let unread = row.hasUnread
    return HStack(spacing: 4) {
      if topicsEnabled {
        Button {
          toggle(row)
        } label: {
          Image(systemName: expanded ? "chevron.down" : "chevron.right")
            .font(AgnesTheme.font(size: 9, weight: .semibold))
            .foregroundStyle(AgnesTheme.textMuted)
            .frame(width: 14, height: AgnesTheme.railRowHeight)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(expanded ? Vocabulary.railHideTopics : Vocabulary.railShowTopics)
      }
      Button {
        Task {
          await app.openAgentConversation(
            agentSlug: row.agentSlug, sessionID: row.sessionID, chat: chat)
        }
      } label: {
        HStack(spacing: 6) {
          Image(systemName: row.isPersonalAgent ? "sparkles" : "cpu")
            .font(AgnesTheme.font(size: 12))
            .foregroundStyle(row.isPersonalAgent ? AgnesTheme.assistant : AgnesTheme.textMuted)
            .frame(width: 16)
            .help(row.isPersonalAgent ? Vocabulary.railPersonalAgent : row.displayName)
          Text(row.displayName)
            .font(
              selected || unread ? AgnesTheme.railRowSelectedFont : AgnesTheme.railRowFont)
            .foregroundStyle(selected ? AgnesTheme.selectedInk : AgnesTheme.text)
            .lineLimit(1)
          Spacer(minLength: 0)
          if unread { UnreadDot() }
        }
        .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
        .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
      .accessibilityLabel(rowAccessibility(row.displayName, unread: unread, personal: row.isPersonalAgent))
      if topicsEnabled {
        Button {
          sheet = .new(agentSlug: row.agentSlug, agentName: row.displayName)
        } label: {
          Image(systemName: "plus")
            .font(AgnesTheme.font(size: 11, weight: .semibold))
            .foregroundStyle(AgnesTheme.textMuted)
            .frame(width: 18, height: AgnesTheme.railRowHeight)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .help(Vocabulary.railNewTopic)
        .accessibilityLabel(Vocabulary.railNewTopic)
      }
    }
    .padding(.horizontal, AgnesTheme.compactSpacing - 4)
    .agnesRowHighlight(isSelected: selected)
    .contextMenu {
      if topicsEnabled {
        Button(Vocabulary.railNewTopic) {
          sheet = .new(agentSlug: row.agentSlug, agentName: row.displayName)
        }
        Button(Vocabulary.railAllTopics) { sheet = .all(row) }
      }
    }
  }

  private func rowAccessibility(_ name: String, unread: Bool, personal: Bool) -> String {
    var parts = [name]
    if personal { parts.append(Vocabulary.railPersonalAgent) }
    if unread { parts.append(Vocabulary.railUnread) }
    return parts.joined(separator: ", ")
  }

  private func toggle(_ row: AgentConversationRow) {
    if model.expandedAgentIDs.contains(row.agentID) {
      model.expandedAgentIDs.remove(row.agentID)
    } else {
      model.expandedAgentIDs.insert(row.agentID)
    }
  }

  private func topicRow(_ topic: AgentTopicRow, agent: AgentConversationRow) -> some View {
    let selected = isSelected(topic.sessionID)
    let unread = topic.isUnread
    return Button {
      Task { await app.openConversation(topic.sessionID, chat: chat) }
    } label: {
      HStack(spacing: 6) {
        Text(topic.displayTitle)
          .font(selected || unread ? AgnesTheme.railRowSelectedFont : AgnesTheme.bodyFont)
          .foregroundStyle(selected ? AgnesTheme.selectedInk : AgnesTheme.textSecondary)
          .lineLimit(1)
        Spacer(minLength: 0)
        if unread { UnreadDot() }
      }
      .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
      .padding(.leading, 36)
      .padding(.trailing, AgnesTheme.compactSpacing)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: selected)
    .accessibilityLabel(rowAccessibility(topic.displayTitle, unread: unread, personal: false))
    .contextMenu {
      Button(Vocabulary.railRenameTopic) {
        sheet = .rename(topicID: topic.sessionID, title: topic.title ?? "")
      }
      Button(Vocabulary.railCloseTopic) { close(topic.sessionID) }
    }
  }

  private func allTopicsRow(_ row: AgentConversationRow) -> some View {
    Button {
      sheet = .all(row)
    } label: {
      Text(Vocabulary.railAllTopics)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
        .padding(.leading, 36)
        .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: false)
  }

  private func close(_ topicID: String) {
    guard let executable = app.executableURL else { return }
    Task { _ = await model.setTopicClosed(topicID: topicID, closed: true, executable: executable) }
  }

  private func openAgentsPage() {
    if AppModel.Destination.agents.isVisible(for: account.identity) {
      app.selectedDestination = .agents
    } else {
      WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.agents)
    }
  }

  @ViewBuilder
  private func sheetContent(_ sheet: TopicSheet) -> some View {
    switch sheet {
    case .new(let slug, let name):
      TopicTitleSheet(
        heading: Vocabulary.railNewTopicHeading(agent: name), initialTitle: "",
        confirmTitle: Vocabulary.railCreateTopic
      ) { title in
        guard let executable = app.executableURL,
          let created = await model.createTopic(agentSlug: slug, title: title, executable: executable)
        else { return false }
        if let row = model.rows.first(where: { $0.agentSlug == slug }) {
          model.expandedAgentIDs.insert(row.agentID)
        }
        await app.openConversation(created.sessionID, chat: chat)
        return true
      }
    case .rename(let topicID, let title):
      TopicTitleSheet(
        heading: Vocabulary.railRenameTopic, initialTitle: title,
        confirmTitle: Vocabulary.commonSave
      ) { newTitle in
        guard let executable = app.executableURL else { return false }
        await model.renameTopic(topicID: topicID, title: newTitle, executable: executable)
        return model.mutationError == nil
      }
    case .all(let row):
      AllTopicsSheet(model: model, app: app, chat: chat, agent: row)
    }
  }
}

struct TopicTitleSheet: View {
  let heading: String
  let initialTitle: String
  let confirmTitle: String
  let onConfirm: (String) async -> Bool

  @Environment(\.dismiss) private var dismiss
  @State private var title = ""
  @State private var isWorking = false

  var body: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
      Text(heading)
        .font(AgnesTheme.font(size: 15, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      TextField(Vocabulary.railTopicTitlePlaceholder, text: $title)
        .textFieldStyle(.roundedBorder)
        .onSubmit(confirm)
      HStack {
        Spacer()
        Button(Vocabulary.commonCancel) { dismiss() }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .keyboardShortcut(.cancelAction)
        Button(confirmTitle, action: confirm)
          .buttonStyle(AgnesPrimaryButtonStyle())
          .keyboardShortcut(.defaultAction)
          .disabled(isWorking || title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
      }
    }
    .padding(20)
    .frame(width: 380)
    .onAppear { title = initialTitle }
  }

  private func confirm() {
    let trimmed = title.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty, !isWorking else { return }
    isWorking = true
    Task {
      let done = await onConfirm(trimmed)
      isWorking = false
      if done { dismiss() }
    }
  }
}

struct AllTopicsSheet: View {
  @ObservedObject var model: AgentConversationsModel
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  let agent: AgentConversationRow

  @Environment(\.dismiss) private var dismiss
  @State private var open: [AgentThreadRow] = []
  @State private var closed: [AgentThreadRow] = []
  @State private var openCursor: String?
  @State private var closedCursor: String?
  @State private var isLoading = false
  @State private var error: String?

  var body: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
      HStack {
        Text(Vocabulary.railAllTopicsHeading(agent: agent.displayName))
          .font(AgnesTheme.font(size: 15, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
        Spacer()
        Button(Vocabulary.desktopSheetClose) { dismiss() }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .keyboardShortcut(.cancelAction)
      }
      if let error {
        Text(error).font(AgnesTheme.metaFont).foregroundStyle(AgnesTheme.warnInk)
      }
      ScrollView {
        VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
          section(Vocabulary.railOpenTopics, rows: open.filter { !$0.isMain }, cursor: openCursor, closed: false)
          section(Vocabulary.railClosedTopics, rows: closed, cursor: closedCursor, closed: true)
        }
      }
      .overlay {
        if isLoading, open.isEmpty, closed.isEmpty { ProgressView() }
      }
    }
    .padding(20)
    .frame(width: 460, height: 460)
    .task { await reload() }
  }

  @ViewBuilder
  private func section(_ title: String, rows: [AgentThreadRow], cursor: String?, closed: Bool)
    -> some View
  {
    Text(title).agnesSectionLabel()
    if rows.isEmpty, !isLoading {
      Text(closed ? Vocabulary.railNoClosedTopics : Vocabulary.railNoOpenTopics)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
    }
    ForEach(rows) { row in
      HStack(spacing: 8) {
        VStack(alignment: .leading, spacing: 2) {
          Text(row.displayTitle)
            .font(row.unread ? AgnesTheme.railRowSelectedFont : AgnesTheme.bodyFont)
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(1)
          if let iso = row.lastMessageAt {
            TimestampText(iso: iso)
          }
        }
        Spacer()
        if closed {
          Button(Vocabulary.railReopenTopic) { reopen(row) }
            .buttonStyle(AgnesSecondaryButtonStyle())
        } else {
          Button(Vocabulary.inboxOpen) {
            Task {
              await app.openConversation(row.sessionID, chat: chat)
              dismiss()
            }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
      .padding(10)
      .agnesCard(padding: 0)
    }
    if let cursor {
      Button(Vocabulary.chatsLoadMore) { loadMore(closed: closed, cursor: cursor) }
        .buttonStyle(.plain)
        .foregroundStyle(AgnesTheme.action)
    }
  }

  private func reload() async {
    guard let executable = app.executableURL else { return }
    isLoading = true
    defer { isLoading = false }
    do {
      async let openPage = model.threads(
        agentSlug: agent.agentSlug, closed: false, cursor: nil, executable: executable)
      async let closedPage = model.threads(
        agentSlug: agent.agentSlug, closed: true, cursor: nil, executable: executable)
      let (first, second) = try await (openPage, closedPage)
      open = first.rows
      openCursor = first.nextCursor
      closed = second.rows
      closedCursor = second.nextCursor
      error = nil
    } catch is CancellationError {
      return
    } catch {
      self.error = error.localizedDescription
    }
  }

  private func loadMore(closed isClosed: Bool, cursor: String) {
    guard let executable = app.executableURL else { return }
    Task {
      do {
        let page = try await model.threads(
          agentSlug: agent.agentSlug, closed: isClosed, cursor: cursor, executable: executable)
        if isClosed {
          closed += page.rows.filter { row in !closed.contains { $0.id == row.id } }
          closedCursor = page.nextCursor
        } else {
          open += page.rows.filter { row in !open.contains { $0.id == row.id } }
          openCursor = page.nextCursor
        }
      } catch {
        self.error = error.localizedDescription
      }
    }
  }

  private func reopen(_ row: AgentThreadRow) {
    guard let executable = app.executableURL else { return }
    Task {
      if await model.setTopicClosed(topicID: row.sessionID, closed: false, executable: executable) {
        await reload()
      } else {
        error = model.mutationError
      }
    }
  }
}

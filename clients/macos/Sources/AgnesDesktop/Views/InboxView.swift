import AgnesCore
import SwiftUI

struct InboxView: View {
  @ObservedObject var model: InboxModel
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  @ObservedObject var agentConversations: AgentConversationsModel

  private var executable: URL? { app.executableURL }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      header
      Divider().overlay(AgnesTheme.divider)
      content
    }
    .background(AgnesTheme.canvas)
    .task(id: executable) {
      guard let executable else { return }
      await model.markSeen(executable: executable)
      guard model.availability != .needsUpdate else {
        fallBackToBrowser()
        return
      }
      await model.load(model.section, executable: executable)
    }
    .onChange(of: model.section) { _, section in
      guard let executable, !model.loadedSections.contains(section) else { return }
      Task { await model.load(section, executable: executable) }
    }
  }

  private var header: some View {
    VStack(alignment: .leading, spacing: 12) {
      Text(Vocabulary.railInbox)
        .font(AgnesTheme.pageTitleFont)
        .foregroundStyle(AgnesTheme.text)
      HStack(spacing: 6) {
        ForEach(InboxSection.allCases) { section in
          tab(section)
        }
        Spacer()
        if !model.rows(model.section).isEmpty, hasUnread(in: model.section) {
          Button(Vocabulary.inboxMarkAllRead) {
            guard let executable else { return }
            Task { await model.markAllRead(model.section, executable: executable) }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .help(
            model.section == .needsYou ? Vocabulary.inboxMarkAllReadNeedsYouHelp
              : Vocabulary.inboxMarkAllReadHelp)
        }
      }
    }
    .padding(.horizontal, 24)
    .padding(.top, 20)
    .padding(.bottom, 12)
  }

  private func fallBackToBrowser() {
    app.openInstancePath(Vocabulary.Path.inbox, webUrl: account.webUrl)
    app.selectedDestination = .chat
  }

  private func hasUnread(in section: InboxSection) -> Bool {
    model.rows(section).contains(where: \.isUnread)
  }

  private func tab(_ section: InboxSection) -> some View {
    let selected = model.section == section
    return Button {
      model.section = section
    } label: {
      HStack(spacing: 6) {
        Text(section.title)
          .font(selected ? AgnesTheme.railRowSelectedFont : AgnesTheme.railRowFont)
        if let count = model.count(for: section), count > 0 {
          Text(String(count))
            .font(AgnesTheme.font(size: 11, weight: .semibold))
            .padding(.horizontal, 6)
            .padding(.vertical, 1)
            .background(selected ? AgnesTheme.actionTint : AgnesTheme.surfaceSunken, in: Capsule())
        }
      }
      .foregroundStyle(selected ? AgnesTheme.selectedInk : AgnesTheme.textSecondary)
      .padding(.horizontal, 12)
      .padding(.vertical, 6)
      .background(
        selected ? AgnesTheme.actionTint : Color.clear,
        in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius)
      )
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
  }

  @ViewBuilder
  private var content: some View {
    if model.availability == .needsUpdate {
      Color.clear
    } else if model.isDisabledOnServer {
      centered(title: Vocabulary.inboxUnavailable, lede: Vocabulary.inboxUnavailableLede)
    } else if !model.loadedSections.contains(model.section) {
      if let error = model.errorMessage {
        errorState(error)
      } else {
        ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
      }
    } else if model.rows(model.section).isEmpty {
      emptyState
    } else {
      HStack(spacing: 0) {
        list
          .frame(minWidth: 300, idealWidth: 360, maxWidth: 420)
        Divider().overlay(AgnesTheme.border)
        detail
          .frame(maxWidth: .infinity, maxHeight: .infinity)
      }
    }
  }

  private func centered(title: String, lede: String) -> some View {
    VStack(spacing: 8) {
      Text(title)
        .font(AgnesTheme.font(size: 16, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(lede)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
        .frame(maxWidth: 420)
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
  }

  private func errorState(_ message: String) -> some View {
    VStack(spacing: 8) {
      Text(Vocabulary.inboxLoadFailed)
        .font(AgnesTheme.font(size: 14, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(message)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
      Button(Vocabulary.retryButton) {
        guard let executable else { return }
        Task { await model.load(model.section, executable: executable) }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
  }

  @ViewBuilder
  private var emptyState: some View {
    switch model.section {
    case .needsYou:
      VStack(spacing: 10) {
        Text(Vocabulary.inboxNeedsYouEmpty)
          .font(AgnesTheme.font(size: 16, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
        Text(Vocabulary.inboxNeedsYouEmptyLede)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.textSecondary)
          .multilineTextAlignment(.center)
          .frame(maxWidth: 420)
        Button(Vocabulary.inboxSeeUpdates) { model.section = .updates }
          .buttonStyle(AgnesSecondaryButtonStyle())
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    case .updates:
      centered(title: Vocabulary.inboxUpdatesEmpty, lede: Vocabulary.inboxUpdatesEmptyLede)
    }
  }

  private var list: some View {
    ScrollView {
      LazyVStack(alignment: .leading, spacing: 2) {
        ForEach(model.groups(model.section)) { group in
          Text(group.label)
            .agnesSectionLabel()
            .padding(.horizontal, 12)
            .padding(.top, 14)
            .padding(.bottom, 4)
          ForEach(group.items) { item in
            row(item)
          }
        }
        if model.nextCursor[model.section] != nil {
          Button(Vocabulary.inboxLoadOlder) {
            guard let executable else { return }
            Task { await model.loadMore(model.section, executable: executable) }
          }
          .buttonStyle(.plain)
          .foregroundStyle(AgnesTheme.action)
          .padding(12)
          .disabled(model.loadingSections.contains(model.section))
        }
      }
      .padding(.horizontal, 8)
      .padding(.bottom, 12)
    }
    .background(AgnesTheme.surface)
  }

  private func row(_ item: NotificationItem) -> some View {
    let selected = model.selectedID == item.id
    return Button {
      guard let executable else { return }
      Task { await model.open(item, executable: executable) }
    } label: {
      HStack(alignment: .top, spacing: 8) {
        if item.isUnread {
          UnreadDot().padding(.top, 6)
        } else {
          Color.clear.frame(width: 7, height: 7)
        }
        VStack(alignment: .leading, spacing: 3) {
          Text(item.title)
            .font(item.isUnread ? AgnesTheme.railRowSelectedFont : AgnesTheme.railRowFont)
            .foregroundStyle(selected ? AgnesTheme.selectedInk : AgnesTheme.text)
            .lineLimit(2)
            .multilineTextAlignment(.leading)
          if let reason = item.reason, !reason.isEmpty {
            Text(reason)
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.textMuted)
              .lineLimit(2)
              .multilineTextAlignment(.leading)
          }
        }
        Spacer(minLength: 4)
        if let iso = item.activityAt {
          TimestampText(iso: iso)
        }
      }
      .padding(.horizontal, 10)
      .padding(.vertical, 8)
      .frame(maxWidth: .infinity, alignment: .leading)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: selected)
    .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
  }

  @ViewBuilder
  private var detail: some View {
    if let item = model.selectedItem {
      ScrollView {
        VStack(alignment: .leading, spacing: 14) {
          Text(InboxKind.label(for: item.kind))
            .agnesSectionLabel()
          Text(item.title)
            .font(AgnesTheme.font(size: 20, weight: .semibold))
            .foregroundStyle(AgnesTheme.text)
            .textSelection(.enabled)
          HStack(spacing: 8) {
            if let iso = item.activityAt { TimestampText(iso: iso) }
            statusPill(item)
          }
          if let reason = item.reason, !reason.isEmpty {
            Text(reason)
              .font(AgnesTheme.bodyFont)
              .foregroundStyle(AgnesTheme.textSecondary)
          }
          if let body = item.body, !body.isEmpty {
            Text(body)
              .font(AgnesTheme.font(size: 14))
              .foregroundStyle(AgnesTheme.text)
              .textSelection(.enabled)
              .fixedSize(horizontal: false, vertical: true)
          }
          HStack(spacing: 8) {
            if route(for: item) != .none {
              Button {
                Task { await follow(item) }
              } label: {
                HStack(spacing: 4) {
                  Text(Vocabulary.inboxOpen)
                  if case .browser = route(for: item) {
                    Image(systemName: "arrow.up.forward.square")
                  }
                }
              }
              .buttonStyle(AgnesPrimaryButtonStyle())
            }
            if !item.isUnread, item.resolvedAt == nil {
              Button(Vocabulary.inboxMarkUnread) {
                guard let executable else { return }
                Task { await model.markUnread(item, executable: executable) }
              }
              .buttonStyle(AgnesSecondaryButtonStyle())
            }
          }
        }
        .frame(maxWidth: 640, alignment: .leading)
        .padding(28)
        .frame(maxWidth: .infinity, alignment: .leading)
      }
    } else {
      Text(Vocabulary.inboxSelectPrompt)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }
  }

  @ViewBuilder
  private func statusPill(_ item: NotificationItem) -> some View {
    if item.resolvedAt != nil {
      pill(Vocabulary.inboxHandled, ink: AgnesTheme.successInk, background: AgnesTheme.successBackground)
    } else if item.needsYou {
      pill(Vocabulary.inboxStillNeedsYou, ink: AgnesTheme.warnInk, background: AgnesTheme.warnBackground)
    }
  }

  private func pill(_ text: String, ink: Color, background: Color) -> some View {
    Text(text)
      .font(.caption.weight(.semibold))
      .foregroundStyle(ink)
      .padding(.horizontal, 8)
      .padding(.vertical, 2)
      .background(background, in: Capsule())
  }

  private func route(for item: NotificationItem) -> InboxRoute {
    InboxRoute.resolve(item)
  }

  private func follow(_ item: NotificationItem) async {
    switch route(for: item) {
    case .chatSession(let id):
      if agentConversations.target(forSession: id) != nil {
        await app.openAgentThread(id, chat: chat)
      } else {
        await app.openConversation(id, chat: chat)
      }
    case .agentConversation(let agentID):
      if let row = agentConversations.rows.first(where: { $0.agentID == agentID }) {
        await app.openAgentConversation(agentSlug: row.agentSlug, sessionID: row.sessionID, chat: chat)
      } else if let slug = chat.agentCards.first(where: { $0.id == agentID })?.slug {
        await app.openAgentConversation(agentSlug: slug, sessionID: nil, chat: chat)
      } else if let url = item.url {
        app.openInstancePath(url, webUrl: account.webUrl)
      }
    case .browser(let path):
      app.openInstancePath(path, webUrl: account.webUrl)
    case .none:
      break
    }
  }
}

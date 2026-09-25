import AppKit
import SwiftUI

struct ChatView: View {
  @ObservedObject var model: ChatModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  @ObservedObject var dashboard: ChatDashboardModel
  @State private var isFilesDrawerPresented = false

  /// Spec 3.6: the Turn / Session / Raw column only shows with Developer
  /// mode on AND the Developer menu's "Show chat inspector" toggled on.
  private var isChatInspectorVisible: Bool { app.isChatInspectorVisible }

  /// Round 1 (final review, finding 1): a plain stored property here was
  /// reinitialized on every `ChatView(model:)` construction — which SwiftUI
  /// does on every body re-evaluation of the parent — so the cap, the
  /// eviction and the whole point of `ChatMarkdownCache` were dead in
  /// production. Forwarding `model.markdownCache` instead of holding a
  /// separate `@State` ties the cache's lifetime to the model's, which is
  /// what the cap and `retainOnly` were already designed around. Not
  /// `private`: `ChatViewTests` (or an equivalent identity check) reads it
  /// through `@testable import` to prove two `ChatView`s over the same model
  /// share one cache instance.
  var cache: ChatMarkdownCache { model.markdownCache }

  var body: some View {
    HStack(spacing: 0) {
      VStack(spacing: 0) {
        banners
        if model.selectedConversationID == nil {
          ChatEmptyStateView(dashboard: dashboard, chat: model, app: app, account: account)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
          threadHeader
          Divider().overlay(AgnesTheme.border)
          ChatTranscriptView(model: model, cache: cache)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        Divider().overlay(AgnesTheme.border)
        ChatComposerView(model: model, app: app, account: account)
      }
      .frame(maxWidth: .infinity)

      if isChatInspectorVisible {
        Divider().overlay(AgnesTheme.border)
        ChatInspectorView(model: model)
          .frame(width: AgnesTheme.inspectorWidth)
      }
    }
    .background(AgnesTheme.canvas)
    .task {
      // Task 3 review, Minor 9: the agent list belongs to whoever renders
      // the agent picker — since the rail no longer does (finding 3), this
      // screen owns the refresh instead of the retired `ChatSidebarView`.
      await model.refreshAgents()
    }
  }

  /// The open conversation's header (spec 3.2/5.3): title, an optional agent
  /// badge, the Files drawer, and Copy transcript.
  private var threadHeader: some View {
    HStack(spacing: 10) {
      Text(threadTitle)
        .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .body))
        .foregroundStyle(AgnesTheme.text)
        .lineLimit(1)
      if let agentName = model.agentForCurrentConversation?.name {
        Text(agentName)
          .font(.caption2.weight(.semibold))
          .padding(.horizontal, 7)
          .padding(.vertical, 3)
          .background(AgnesTheme.actionTint, in: Capsule())
      }
      Spacer(minLength: 8)
      Button {
        isFilesDrawerPresented = true
      } label: {
        Label(Vocabulary.chatFiles, systemImage: "folder")
          .font(.caption)
      }
      .buttonStyle(.plain)
      .popover(isPresented: $isFilesDrawerPresented, arrowEdge: .bottom) {
        ChatFilesDrawerView(chat: model, executable: app.executableURL)
      }
      Button {
        copyTranscript()
      } label: {
        Text(model.isCopyingTranscript ? Vocabulary.chatCopying : Vocabulary.chatCopyTranscript)
          .font(.caption)
      }
      .buttonStyle(.plain)
      .disabled(model.isCopyingTranscript)
    }
    .padding(.horizontal, 14)
    .padding(.vertical, 8)
    .background(AgnesTheme.surface)
  }

  private var threadTitle: String { currentConversationRow?.displayTitle ?? "" }

  private var currentConversationRow: ConversationRow? {
    guard let id = model.selectedConversationID else { return nil }
    return model.conversations.first { $0.id == id }
  }

  private func copyTranscript() {
    guard let executable = app.executableURL else { return }
    Task {
      guard let markdown = await model.copyTranscript(executable: executable) else { return }
      let pasteboard = NSPasteboard.general
      pasteboard.clearContents()
      pasteboard.setString(markdown, forType: .string)
    }
  }

  @ViewBuilder
  private var banners: some View {
    VStack(spacing: 0) {
      if let error = model.connectionError {
        banner(error, icon: "exclamationmark.triangle.fill", tint: .orange) { EmptyView() }
      }
      if let fatal = model.currentState.lastFatal {
        banner(fatal, icon: "bolt.slash.fill", tint: .red) {
          Button(Vocabulary.chatStartNewConversation) { Task { await model.startFresh() } }
            .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
      if model.currentState.isReadOnly {
        banner(
          Vocabulary.chatReadOnlyNotice,
          icon: "lock.fill", tint: AgnesTheme.textMuted
        ) { EmptyView() }
      }
      // Fix round 1, Important 1 / Minor 6: takes priority over the
      // uncertainty and reconnect banners below — once the server has
      // confirmed this conversation is gone, offering "Reconnect" (which
      // would only spawn `agnes chat --session <deleted id>` and fail) is
      // a dead end, not a recovery.
      if let notice = model.deletedElsewhereNotice {
        banner(notice, icon: "trash.slash", tint: AgnesTheme.textMuted) { EmptyView() }
      } else if model.currentState.executionMayContinue {
        banner(model.uncertainBannerText, icon: "questionmark.circle.fill", tint: .orange) {
          HStack(spacing: 8) {
            Button(Vocabulary.commonCancel) { Task { await model.cancelUncertainTurn() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
            Button(Vocabulary.chatNewConversation) { Task { await model.startFresh() } }
              .buttonStyle(AgnesPrimaryButtonStyle())
            Button(Vocabulary.chatRefreshHistory) { Task { await model.refreshHistory() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
            Button(Vocabulary.chatContinueAnyway) { Task { await model.continueAnyway() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
          }
        }
      } else if !model.isConnected, let disconnection = model.currentState.lastDisconnection {
        banner(disconnection, icon: "wifi.slash", tint: AgnesTheme.textMuted) {
          Button(Vocabulary.chatReconnect) {
            guard let id = model.selectedConversationID else { return }
            Task { await model.select(conversationID: id) }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
    }
  }

  private func banner<Actions: View>(
    _ text: String,
    icon: String,
    tint: Color,
    @ViewBuilder actions: () -> Actions
  ) -> some View {
    HStack(alignment: .top, spacing: 10) {
      Image(systemName: icon).foregroundStyle(tint)
      Text(text)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
      Spacer(minLength: 8)
      actions()
    }
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(AgnesTheme.surfaceMuted)
  }
}

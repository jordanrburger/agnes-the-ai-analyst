import SwiftUI

struct ChatView: View {
  @ObservedObject var model: ChatModel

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
      ChatSidebarView(model: model)
        .frame(width: AgnesTheme.sidebarWidth)
      Divider().overlay(AgnesTheme.border)

      VStack(spacing: 0) {
        banners
        ChatTranscriptView(model: model, cache: cache)
          .frame(maxWidth: .infinity, maxHeight: .infinity)
        Divider().overlay(AgnesTheme.border)
        ChatComposerView(model: model)
      }
      .frame(maxWidth: .infinity)

      Divider().overlay(AgnesTheme.border)
      ChatInspectorView(model: model)
        .frame(width: AgnesTheme.inspectorWidth)
    }
    .background(AgnesTheme.canvas)
  }

  @ViewBuilder
  private var banners: some View {
    VStack(spacing: 0) {
      if let error = model.connectionError {
        banner(error, icon: "exclamationmark.triangle.fill", tint: .orange) { EmptyView() }
      }
      if let fatal = model.currentState.lastFatal {
        banner(fatal, icon: "bolt.slash.fill", tint: .red) {
          Button("Start a new conversation") { Task { await model.startFresh() } }
            .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
      if model.currentState.isReadOnly {
        banner(
          "This conversation is read-only: it is archived, or it has no agent to resume with.",
          icon: "lock.fill", tint: AgnesTheme.textMuted
        ) { EmptyView() }
      }
      if model.currentState.executionMayContinue {
        banner(model.uncertainBannerText, icon: "questionmark.circle.fill", tint: .orange) {
          HStack(spacing: 8) {
            Button("Cancel") { Task { await model.cancelUncertainTurn() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
            Button("New conversation") { Task { await model.startFresh() } }
              .buttonStyle(AgnesPrimaryButtonStyle())
            Button("Refresh history") { Task { await model.refreshHistory() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
            Button("Continue anyway") { Task { await model.continueAnyway() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
          }
        }
      } else if !model.isConnected, let disconnection = model.currentState.lastDisconnection {
        banner(disconnection, icon: "wifi.slash", tint: AgnesTheme.textMuted) {
          Button("Reconnect") {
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

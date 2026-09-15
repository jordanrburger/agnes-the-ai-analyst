import SwiftUI

struct ChatView: View {
  @ObservedObject var model: ChatModel
  @State private var manualSlug = ""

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
          // Task 3 review, Important 3: "New chat" lands here — no
          // conversation, no live CLI child — rather than a modal agent
          // picker anchored in the now-retired `ChatSidebarView`. The full
          // spec 3.2 empty state (greeting, suggestions, door cards) is
          // Task 7's; this is the minimal stand-in.
          emptyState
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
          ChatTranscriptView(model: model, cache: cache)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        Divider().overlay(AgnesTheme.border)
        agentSelectorRow
        ChatComposerView(model: model)
      }
      .frame(maxWidth: .infinity)

      Divider().overlay(AgnesTheme.border)
      ChatInspectorView(model: model)
        .frame(width: AgnesTheme.inspectorWidth)
    }
    .background(AgnesTheme.canvas)
    .task {
      // Task 3 review, Minor 9: the agent list belongs to whoever renders
      // the agent picker — since the rail no longer does (finding 3), this
      // screen owns the refresh instead of the retired `ChatSidebarView`.
      await model.refreshAgents()
    }
  }

  private var emptyState: some View {
    VStack(spacing: 8) {
      Text("Start a new conversation")
        .font(.title3.weight(.semibold))
        .foregroundStyle(AgnesTheme.text)
      Text("Choose an agent below to begin.")
        .font(.callout)
        .foregroundStyle(AgnesTheme.textSecondary)
    }
  }

  /// Spec 3.2's "agent selector below the composer" — Task 7 builds the
  /// real one (current-agent label, filterable menu, "Manage agents" link);
  /// this is the minimal stand-in that matters for this task: the picker
  /// anchors here, not in the retired `ChatSidebarView`.
  private var agentSelectorRow: some View {
    HStack {
      Button {
        model.isAgentPickerPresented = true
      } label: {
        Label(agentSelectorLabel, systemImage: "person.crop.circle")
          .font(.caption)
      }
      .buttonStyle(.plain)
      .popover(isPresented: $model.isAgentPickerPresented, arrowEdge: .top) {
        agentPicker
      }
      Spacer()
    }
    .padding(.horizontal, 12)
    .padding(.vertical, 6)
  }

  private var agentSelectorLabel: String {
    if let agentID = currentAgentID, let agent = model.agents.first(where: { $0.id == agentID }) {
      return agent.name
    }
    return "Choose an agent"
  }

  private var currentAgentID: String? {
    guard let id = model.selectedConversationID else { return nil }
    return model.conversations.first(where: { $0.id == id })?.agentID
  }

  private var agentPicker: some View {
    VStack(alignment: .leading, spacing: 10) {
      Text("Start a conversation")
        .font(.headline)
      if let error = model.agentsError {
        Text(error)
          .font(.caption)
          .foregroundStyle(.orange)
      }
      ForEach(model.agents) { agent in
        Button {
          model.isAgentPickerPresented = false
          Task { await model.openNew(agentSlug: agent.slug) }
        } label: {
          VStack(alignment: .leading, spacing: 2) {
            Text(agent.name).font(.system(size: 13, weight: .medium))
            Text(agent.slug).font(.caption2.monospaced()).foregroundStyle(AgnesTheme.textMuted)
          }
          .frame(maxWidth: .infinity, alignment: .leading)
          .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
      }
      Divider()
      HStack {
        TextField("agent-slug", text: $manualSlug)
          .textFieldStyle(.roundedBorder)
        Button("Open") {
          let slug = manualSlug.trimmingCharacters(in: .whitespacesAndNewlines)
          guard !slug.isEmpty else { return }
          model.isAgentPickerPresented = false
          Task { await model.openNew(agentSlug: slug) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
      }
    }
    .padding(14)
    .frame(width: 320)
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
            Button("Continue anyway") { model.continueAnyway() }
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

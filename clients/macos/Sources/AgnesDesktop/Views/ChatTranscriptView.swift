import AppKit
import SwiftUI

struct ChatTranscriptView: View {
  @ObservedObject var model: ChatModel
  let cache: ChatMarkdownCache

  @State private var isPinnedToBottom = true

  private static let bottomAnchor = "transcript-bottom"

  var body: some View {
    GeometryReader { geometry in
      let column = min(AgnesTheme.readingColumnWidth, max(0, geometry.size.width - 48))
      transcript(column: column)
    }
  }

  private func transcript(column: CGFloat) -> some View {
    ScrollViewReader { proxy in
      ScrollView {
        LazyVStack(alignment: .leading, spacing: 18) {
          if model.currentState.items.isEmpty, let card = model.agentScopedIntroAgent {
            agentScopedIntro(card)
          }
          if model.currentState.historyTruncated {
            banner(
              Vocabulary.chatHistoryTruncatedNotice,
              icon: "clock.arrow.circlepath",
              tint: AgnesTheme.textMuted)
          }
          ForEach(model.currentState.items) { item in
            row(item, column: column).id(item.id)
          }
          // A zero-height sentinel: visible exactly when the reader is at the
          // bottom, which is the only time auto-scroll should follow.
          Color.clear
            .frame(height: 1)
            .id(Self.bottomAnchor)
            .onAppear { isPinnedToBottom = true }
            .onDisappear { isPinnedToBottom = false }
        }
        .frame(width: column)
        .padding(.vertical, 24)
        .frame(maxWidth: .infinity)
      }
      .onChange(of: model.currentState.items.count) { _, _ in
        guard isPinnedToBottom else { return }
        withAnimation(.easeOut(duration: 0.15)) {
          proxy.scrollTo(Self.bottomAnchor, anchor: .bottom)
        }
      }
      // The cache also evicts by visibility, not only by its entry cap — a
      // conversation switch (or a teardown that settles items into a
      // different key) drops every cached parse that does not belong to
      // what is now on screen.
      .onChange(of: model.selectedConversationID) { _, _ in
        let visible = Set(model.currentState.items.map(\.id))
        Task { await cache.retainOnly(visible) }
      }
    }
  }

  /// Spec 3.2's agent-scoped intro: shown in place of the empty transcript
  /// for a conversation just opened with a named, non-default agent (from
  /// Agents → Chat, or the composer's own selector) —
  /// `ChatModel.agentScopedIntroAgent` carries the gating.
  private func agentScopedIntro(_ card: AgentCard) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      Text(Vocabulary.chatAgentIntroEyebrow)
        .font(.caption.weight(.semibold))
        .foregroundStyle(AgnesTheme.textMuted)
      Text(Vocabulary.chatAgentIntroHeading(name: card.name ?? card.slug ?? card.id))
        .font(AgnesTheme.font(size: 20, weight: .bold))
        .foregroundStyle(AgnesTheme.text)
      // The web always renders a role line,
      // falling back to a sentence about the ARRANGEMENT rather than the
      // agent (`chat.js:2670-2677`) when its owner wrote none — an agent
      // with no role would otherwise get an eyebrow and a heading and
      // nothing explaining what it is.
      let roleText = card.role?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
      Text(roleText.isEmpty ? Vocabulary.chatAgentIntroRoleFallback : roleText)
        .font(.callout)
        .foregroundStyle(AgnesTheme.textSecondary)
    }
    .frame(maxWidth: .infinity, alignment: .leading)
    .padding(.bottom, 8)
  }

  @ViewBuilder
  private func row(_ item: TranscriptItem, column: CGFloat) -> some View {
    switch item.kind {
    case .user:
      VStack(alignment: .trailing, spacing: 4) {
        bubble(
          item, alignment: .trailing, background: AgnesTheme.userBubble,
          maxWidth: column * AgnesTheme.userBubbleWidthFraction)
        messageActionsRow(item, alignment: .trailing, isLatestAssistant: false)
      }
    case .agent:
      VStack(alignment: .leading, spacing: 4) {
        agentBubble(item)
        messageActionsRow(item, alignment: .leading, isLatestAssistant: isLatestAssistantMessage(item))
      }
    case .activity:
      activityRow(item)
    case .note:
      noteRow(item, column: column)
    }
  }

  /// Spec 3.2: "Ask again" is offered on the latest assistant message only.
  private func isLatestAssistantMessage(_ item: TranscriptItem) -> Bool {
    model.currentState.items.last { $0.kind == .agent }?.id == item.id
  }

  /// The `.msg-actions` row (spec 3.2): timestamp, per-message Copy, and —
  /// on the latest assistant message only — Ask again.
  private func messageActionsRow(
    _ item: TranscriptItem, alignment: HorizontalAlignment, isLatestAssistant: Bool
  ) -> some View {
    HStack(spacing: 10) {
      if let createdAt = item.createdAt,
        let relative = ConversationTimeFormatting.relative(from: createdAt)
      {
        Text(relative)
      }
      Button(Vocabulary.chatCopyMessage) { copyToPasteboard(item.text) }
        .buttonStyle(.plain)
      if isLatestAssistant {
        Button(Vocabulary.chatAskAgain) { Task { await model.askAgain() } }
          .buttonStyle(.plain)
          .disabled(!model.canAskAgain)
      }
    }
    .font(.caption2)
    .foregroundStyle(AgnesTheme.textMuted)
    .frame(maxWidth: .infinity, alignment: alignment == .trailing ? .trailing : .leading)
  }

  private func copyToPasteboard(_ text: String) {
    let pasteboard = NSPasteboard.general
    pasteboard.clearContents()
    pasteboard.setString(text, forType: .string)
  }

  /// A non-standard history role (e.g. `tool`, `system`): rendered as a
  /// plain bubble plus the same raw-payload disclosure `.activity` rows get,
  /// so it is genuinely "inspectable" rather than a bubble with no way to
  /// see the message it came from.
  private func noteRow(_ item: TranscriptItem, column: CGFloat) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      bubble(
        item, alignment: .leading, background: AgnesTheme.surfaceMuted,
        maxWidth: column * AgnesTheme.userBubbleWidthFraction)
      if let raw = item.raw {
        DisclosureGroup("Inspect \(item.role)") {
          LazyRawJSONView(raw: raw).frame(minHeight: 120)
        }
        .font(.caption)
      }
    }
  }

  private func bubble(
    _ item: TranscriptItem, alignment: HorizontalAlignment, background: Color, maxWidth: CGFloat
  ) -> some View {
    let edge: Alignment = alignment == .trailing ? .trailing : .leading
    return VStack(alignment: alignment, spacing: 4) {
      Text(item.text)
        .font(AgnesTheme.font(size: 14))
        .foregroundStyle(AgnesTheme.text)
        .textSelection(.enabled)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.horizontal, 14)
        .padding(.vertical, 8)
        .background(background, in: RoundedRectangle(cornerRadius: AgnesTheme.bubbleRadius))
        .frame(maxWidth: maxWidth, alignment: edge)
      tagRow(item)
    }
    .frame(maxWidth: .infinity, alignment: edge)
  }

  private func agentBubble(_ item: TranscriptItem) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      if ChatRenderPolicy.rendersAsPlainText(isStreaming: item.isOpen, byteCount: item.byteCount) {
        Text(item.text)
          .font(AgnesTheme.font(size: 14))
          .foregroundStyle(AgnesTheme.text)
          .textSelection(.enabled)
      } else {
        CachedMarkdown(cache: cache, id: item.id, revision: item.revision, text: item.text)
      }
      if item.contentTruncated {
        Text(Vocabulary.chatMessageTruncated)
          .font(.caption2)
          .foregroundStyle(AgnesTheme.warnInk)
      }
      // Approval/question cards (spec 3.7/8) render here once #2489 ships
      // their bodies; this build only gates the capability, per Task 7's
      // scope — the composer keeps #2488's behaviour when the ops are
      // absent.
      if !item.actions.isEmpty {
        HStack(spacing: 8) {
          ForEach(item.actions, id: \.self) { action in
            Button(action) { Task { await model.sendSuggestion(action) } }
              .buttonStyle(AgnesSecondaryButtonStyle())
              .disabled(!model.canSendSuggestions)
          }
        }
      }
      tagRow(item)
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }

  private func activityRow(_ item: TranscriptItem) -> some View {
    DisclosureGroup {
      if let raw = item.raw { LazyRawJSONView(raw: raw).frame(minHeight: 120) }
    } label: {
      Label(item.text, systemImage: "gearshape.2")
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }

  @ViewBuilder
  private func tagRow(_ item: TranscriptItem) -> some View {
    if !item.tags.isEmpty {
      HStack(spacing: 6) {
        ForEach(item.tags, id: \.self) { tag in
          Text(TranscriptTag.displayName(for: tag))
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 7)
            .padding(.vertical, 3)
            .background(AgnesTheme.surfaceMuted, in: Capsule())
            .foregroundStyle(AgnesTheme.warnInk)
        }
      }
    }
  }

  private func banner(_ text: String, icon: String, tint: Color) -> some View {
    Label(text, systemImage: icon)
      .font(.caption)
      .foregroundStyle(tint)
      .frame(maxWidth: .infinity, alignment: .leading)
  }
}

/// Parses off the main actor and drops a stale result: at most one outstanding
/// parse per message.
private struct CachedMarkdown: View {
  let cache: ChatMarkdownCache
  let id: String
  let revision: Int
  let text: String

  @State private var blocks: [AgentMarkdownBlock] = []
  @State private var renderedRevision = -1

  var body: some View {
    Group {
      // `AgentMarkdownView(blocks: [])` on first mount rendered nothing at
      // all — every agent bubble flashed empty for one frame, even when the
      // cache already held the parse (e.g. scrolling a long, already-loaded
      // transcript). Plain, unstyled text is present from the first frame
      // and upgrades in place once the parse lands.
      if renderedRevision < 0 {
        Text(text)
          .font(AgnesTheme.font(size: 13, weight: .regular))
          .textSelection(.enabled)
      } else {
        AgentMarkdownView(blocks: blocks)
      }
    }
    .task(id: revision) {
      let parsed = await cache.blocks(id: id, revision: revision, text: text)
      guard revision > renderedRevision else { return }
      renderedRevision = revision
      blocks = parsed
    }
  }
}

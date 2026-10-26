import AgnesCore
import AppKit
import SwiftUI

struct ChatTranscriptView: View {
  @ObservedObject var model: ChatModel
  let cache: ChatMarkdownCache
  var brand: String = Vocabulary.brandDefaultName

  @State private var isPinnedToBottom = true
  @State private var expandedSteps: Set<String> = []
  @State private var expandedAssumptions: Set<String> = []
  @State private var earlierAnchor: String?

  private static let bottomAnchor = "transcript-bottom"
  private static let workingAnchor = "transcript-working"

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
          if model.currentState.earlierCursor != nil {
            loadEarlierRow()
          } else if model.currentState.historyTruncated {
            banner(
              Vocabulary.chatHistoryTruncatedNotice,
              icon: "clock.arrow.circlepath",
              tint: AgnesTheme.textMuted)
          }
          let blocks = ToolSteps.blocks(from: model.currentState.items)
          ForEach(blocks) { block in
            switch block {
            case .item(let item):
              row(item, column: column).id(item.id)
            case .steps(let id, let steps):
              stepsRow(
                id: id, steps: steps,
                isRunning: model.turn.isActive && block.id == blocks.last?.id
              ).id(id)
            }
          }
          if model.awaitsTurnOutput {
            TurnWorkingLabel(startedAt: model.turnStartedAt)
              .frame(maxWidth: .infinity, alignment: .leading)
              .id(Self.workingAnchor)
          }
          // A zero-height sentinel: visible exactly when the reader is at the
          // bottom, which is the only time auto-scroll should follow.
          Color.clear
            .frame(height: 1)
            .id(Self.bottomAnchor)
            .onAppear {
              isPinnedToBottom = true
              model.setTranscriptBottomVisible(true)
            }
            .onDisappear {
              isPinnedToBottom = false
              model.setTranscriptBottomVisible(false)
            }
        }
        .frame(width: column)
        .padding(.vertical, 24)
        .frame(maxWidth: .infinity)
      }
      .defaultScrollAnchor(.bottom)
      .id(model.selectedConversationID)
      .onChange(of: model.snapshotGeneration) { _, generation in
        guard isPinnedToBottom else { return }
        Task { @MainActor in
          proxy.scrollTo(Self.bottomAnchor, anchor: .bottom)
          model.reportTranscriptBottomVisible(generation: generation)
        }
      }
      .onChange(of: model.isLoadingEarlier) { wasLoading, isLoading in
        guard wasLoading, !isLoading, let anchor = earlierAnchor else { return }
        earlierAnchor = nil
        proxy.scrollTo(anchor, anchor: .top)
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
    case .card:
      if let card = item.card {
        InteractiveCardView(card: card, model: model, brand: brand)
      }
    }
  }

  private func loadEarlierRow() -> some View {
    HStack(spacing: 8) {
      Spacer()
      if model.isLoadingEarlier {
        ProgressView().controlSize(.small)
      }
      Button(Vocabulary.chatLoadEarlier) {
        earlierAnchor = model.currentState.items.first?.id
        Task { await model.loadEarlier() }
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
      .disabled(!model.canLoadEarlier)
      Spacer()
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
    let parsed = SourcesTrailer.parse(item.text)
    return VStack(alignment: .leading, spacing: 8) {
      if ChatRenderPolicy.rendersAsPlainText(isStreaming: item.isOpen, byteCount: item.byteCount) {
        Text(parsed.text)
          .font(AgnesTheme.font(size: 14))
          .foregroundStyle(AgnesTheme.text)
          .textSelection(.enabled)
      } else {
        CachedMarkdown(cache: cache, id: item.id, revision: item.revision, text: parsed.text)
      }
      if let block = parsed.block {
        sourcesRows(block, itemID: item.id)
      }
      if item.contentTruncated {
        Text(Vocabulary.chatMessageTruncated)
          .font(.caption2)
          .foregroundStyle(AgnesTheme.warnInk)
      }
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

  private func stepsRow(id: String, steps: [ToolSteps.Step], isRunning: Bool) -> some View {
    let isExpanded = expandedSteps.contains(id)
    return VStack(alignment: .leading, spacing: 6) {
      Button {
        if isExpanded { expandedSteps.remove(id) } else { expandedSteps.insert(id) }
      } label: {
        HStack(spacing: 6) {
          Image(systemName: isExpanded ? "chevron.down" : "chevron.right")
            .font(AgnesTheme.font(size: 9, weight: .semibold))
            .frame(width: 10)
          if isRunning, let current = steps.last {
            RunningStepLabel(title: current.title)
          } else {
            Text(steps.count == 1 ? Vocabulary.chatStepsOne : Vocabulary.chatStepsCount(count: steps.count))
          }
        }
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
      if isExpanded {
        VStack(alignment: .leading, spacing: 6) {
          ForEach(steps) { step in
            stepDetail(step)
          }
        }
        .padding(.leading, 16)
      }
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }

  private func stepDetail(_ step: ToolSteps.Step) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      Text(step.title)
        .font(AgnesTheme.font(size: 12, weight: .medium))
        .foregroundStyle(AgnesTheme.textSecondary)
        .help(step.name)
      if let result = step.result {
        DisclosureGroup {
          LazyRawJSONView(raw: result).frame(minHeight: 120)
        } label: {
          Text(Vocabulary.chatStepResult)
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.textMuted)
        }
      }
    }
  }

  @ViewBuilder
  private func sourcesRows(_ block: SourcesBlock, itemID: String) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      HStack(alignment: .firstTextBaseline, spacing: 10) {
        Text(Vocabulary.chatSourcesLabel).agnesSectionLabel()
        if block.provenance.isEmpty {
          Text(Vocabulary.chatSourcesNone)
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.textMuted)
        } else {
          FlowLayout(spacing: 6) {
            ForEach(Array(block.provenance.enumerated()), id: \.offset) { _, claim in
              sourceChip(claim)
            }
          }
        }
      }
      if !block.assumptions.isEmpty {
        assumptionsRow(block, itemID: itemID)
      }
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }

  private func sourceChip(_ claim: SourceClaim) -> some View {
    HStack(spacing: 4) {
      Text(Self.claimLabel(claim.kind))
        .foregroundStyle(AgnesTheme.textMuted)
      Text(claim.ref)
        .foregroundStyle(AgnesTheme.text)
        .lineLimit(1)
        .truncationMode(.middle)
    }
    .font(AgnesTheme.metaFont)
    .padding(.horizontal, 8)
    .padding(.vertical, 3)
    .background(AgnesTheme.surfaceMuted, in: Capsule())
    .help(claim.ref)
  }

  private func assumptionsRow(_ block: SourcesBlock, itemID: String) -> some View {
    let isExpanded = expandedAssumptions.contains(itemID)
    return VStack(alignment: .leading, spacing: 8) {
      Button {
        if isExpanded {
          expandedAssumptions.remove(itemID)
        } else {
          expandedAssumptions.insert(itemID)
        }
      } label: {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
          Text(Vocabulary.chatAssumptionsLabel).agnesSectionLabel()
          Text(String(block.assumptions.count))
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.textSecondary)
          if block.judgedCount > 0 {
            Text(Vocabulary.chatAssumptionsJudged(count: block.judgedCount))
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.warnInk)
          }
          Image(systemName: isExpanded ? "chevron.up" : "chevron.down")
            .font(AgnesTheme.font(size: 9, weight: .semibold))
            .foregroundStyle(AgnesTheme.textMuted)
        }
        .contentShape(Rectangle())
      }
      .buttonStyle(.plain)
      if isExpanded {
        VStack(alignment: .leading, spacing: 8) {
          ForEach(Array(block.assumptions.enumerated()), id: \.offset) { _, claim in
            assumptionDetail(claim)
          }
        }
      }
    }
  }

  private func assumptionDetail(_ claim: SourceClaim) -> some View {
    VStack(alignment: .leading, spacing: 3) {
      HStack(alignment: .firstTextBaseline, spacing: 6) {
        Text(Self.originLabel(claim.origin))
          .font(AgnesTheme.font(size: 11, weight: .medium))
          .foregroundStyle(claim.origin == "judgment" ? AgnesTheme.warnInk : AgnesTheme.textSecondary)
          .padding(.horizontal, 6)
          .padding(.vertical, 1)
          .background(
            claim.origin == "judgment" ? AgnesTheme.warnBackground : AgnesTheme.surfaceMuted,
            in: Capsule())
        Text(claim.ref)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.text)
          .fixedSize(horizontal: false, vertical: true)
      }
      if let why = claim.why {
        Text(why)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
          .fixedSize(horizontal: false, vertical: true)
      }
    }
    .textSelection(.enabled)
  }

  static func claimLabel(_ kind: String) -> String {
    switch kind {
    case "table": Vocabulary.chatClaimTable
    case "metric": Vocabulary.chatClaimMetric
    case "glossary": Vocabulary.chatClaimGlossary
    case "document": Vocabulary.chatClaimDocument
    case "artifact": Vocabulary.chatClaimArtifact
    case "memory": Vocabulary.chatClaimMemory
    case "decision": Vocabulary.chatClaimDecision
    default: kind
    }
  }

  static func originLabel(_ origin: String?) -> String {
    switch origin {
    case "user": Vocabulary.chatOriginUser
    case "definition": Vocabulary.chatOriginDefinition
    case "data": Vocabulary.chatOriginData
    case "judgment": Vocabulary.chatOriginJudgment
    default: Vocabulary.chatOriginUnstated
    }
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

private struct RunningStepLabel: View {
  let title: String
  @State private var startedAt = Date()

  var body: some View {
    TimelineView(.periodic(from: .now, by: 1)) { context in
      Text(
        Vocabulary.chatStepRunning(
          step: title, seconds: max(0, Int(context.date.timeIntervalSince(startedAt)))))
    }
  }
}

struct FlowLayout: Layout {
  var spacing: CGFloat = 6

  func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
    let rows = arrange(width: proposal.width ?? .infinity, subviews: subviews)
    let height = rows.reduce(0) { $0 + $1.height } + spacing * CGFloat(max(0, rows.count - 1))
    let width = rows.map(\.width).max() ?? 0
    return CGSize(width: proposal.width ?? width, height: height)
  }

  func placeSubviews(
    in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()
  ) {
    var y = bounds.minY
    for row in arrange(width: bounds.width, subviews: subviews) {
      var x = bounds.minX
      for index in row.indices {
        let size = subviews[index].sizeThatFits(ProposedViewSize(width: bounds.width, height: nil))
        subviews[index].place(
          at: CGPoint(x: x, y: y), proposal: ProposedViewSize(width: min(size.width, bounds.width), height: size.height))
        x += min(size.width, bounds.width) + spacing
      }
      y += row.height + spacing
    }
  }

  private struct Row {
    var indices: [Int] = []
    var width: CGFloat = 0
    var height: CGFloat = 0
  }

  private func arrange(width: CGFloat, subviews: Subviews) -> [Row] {
    var rows: [Row] = []
    var current = Row()
    for index in subviews.indices {
      let size = subviews[index].sizeThatFits(ProposedViewSize(width: width, height: nil))
      let itemWidth = min(size.width, width)
      if !current.indices.isEmpty, current.width + spacing + itemWidth > width {
        rows.append(current)
        current = Row()
      }
      current.width += (current.indices.isEmpty ? 0 : spacing) + itemWidth
      current.height = max(current.height, size.height)
      current.indices.append(index)
    }
    if !current.indices.isEmpty { rows.append(current) }
    return rows
  }
}

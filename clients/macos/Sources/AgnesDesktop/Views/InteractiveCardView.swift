import AgnesCore
import SwiftUI

struct InteractiveCardView: View {
  let card: InteractiveCard
  @ObservedObject var model: ChatModel
  var brand: String = Vocabulary.brandDefaultName

  @State private var drafts: [Int: QuestionAnswerDraft] = [:]

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      switch card.kind {
      case .approval(let request):
        approval(request)
      case .question(let prompts):
        question(prompts)
      }
      if let notice = card.notice {
        Label(notice, systemImage: "exclamationmark.circle")
          .font(.caption)
          .foregroundStyle(AgnesTheme.warnInk)
          .fixedSize(horizontal: false, vertical: true)
      }
    }
    .padding(14)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
    .overlay(
      RoundedRectangle(cornerRadius: AgnesTheme.cardRadius)
        .strokeBorder(card.phase.acceptsInput ? AgnesTheme.assistantLine : AgnesTheme.border)
    )
  }

  private var isEnabled: Bool {
    card.phase.acceptsInput && model.canIssueCommand && model.rendersInteractiveCards
  }

  private static func approvalQuestion(_ request: ApprovalRequest, brand: String) -> String {
    if let plan = request.plan, !plan.isEmpty { return Vocabulary.chatApprovalPlanQuestion }
    let tool = request.tool?.trimmingCharacters(in: .whitespaces) ?? ""
    if tool == "Bash" { return Vocabulary.chatApprovalRunCommand }
    if !tool.isEmpty, tool != "tool" { return Vocabulary.chatApprovalUseTool(brand: brand, tool: tool) }
    return Vocabulary.chatApprovalContinue(brand: brand)
  }

  @ViewBuilder
  private func approval(_ request: ApprovalRequest) -> some View {
    let question = Self.approvalQuestion(request, brand: brand)
    if case .resolved(let decision, _) = card.phase {
      resolvedLine(Self.approvalOutcome(decision), allowed: Self.isAllowed(decision), detail: question)
    } else {
      Label(Vocabulary.chatApprovalEyebrow(brand: brand), systemImage: "hand.raised")
        .font(.caption.weight(.semibold))
        .foregroundStyle(AgnesTheme.assistantInk)
      Text(question)
        .font(AgnesTheme.font(size: 15, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      if let reason = request.reason, !reason.isEmpty {
        Text(reason)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.textSecondary)
      }
      if let detail = request.plan ?? request.command, !detail.isEmpty, detail != "{}" {
        ScrollView(.horizontal) {
          Text(detail)
            .font(AgnesTheme.monoFont(size: 12))
            .foregroundStyle(AgnesTheme.text)
            .textSelection(.enabled)
            .padding(10)
        }
        .frame(maxHeight: 180)
        .background(AgnesTheme.surfaceSunken, in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius))
      }
      if card.phase.acceptsInput {
        HStack(spacing: 8) {
          Button(Vocabulary.chatApprovalAllow) { decide(.allow) }
            .buttonStyle(AgnesPrimaryButtonStyle())
          Button(Vocabulary.chatApprovalAllowSession) { decide(.allowSession) }
            .buttonStyle(AgnesSecondaryButtonStyle())
          Button(Vocabulary.chatApprovalDeny) { decide(.deny) }
            .buttonStyle(AgnesSecondaryButtonStyle())
        }
        .disabled(!isEnabled)
      } else {
        phaseLine
      }
    }
  }

  private func decide(_ decision: ApprovalDecision) {
    Task { await model.approve(requestID: card.requestID, decision: decision) }
  }

  @ViewBuilder
  private func question(_ prompts: [QuestionPrompt]) -> some View {
    Label(
      prompts.count > 1
        ? Vocabulary.chatQuestionsEyebrow(brand: brand) : Vocabulary.chatQuestionEyebrow(brand: brand),
      systemImage: "questionmark.bubble"
    )
    .font(.caption.weight(.semibold))
    .foregroundStyle(AgnesTheme.assistantInk)
    ForEach(prompts) { prompt in
      promptView(prompt)
    }
    if case .resolved(let decision, let answers) = card.phase {
      HStack(spacing: 6) {
        resolvedBadge(Self.questionOutcome(decision), answered: decision == "answered")
        ForEach(answers.sorted(by: { $0.key < $1.key }), id: \.key) { entry in
          Text(entry.value)
            .font(.caption)
            .padding(.horizontal, 8)
            .padding(.vertical, 2)
            .background(AgnesTheme.assistantSoft, in: Capsule())
            .help(entry.key)
        }
      }
    } else if card.phase.acceptsInput {
      HStack(spacing: 8) {
        Button(Vocabulary.chatQuestionSubmit) {
          guard let answers = InteractiveCardDecoder.answers(for: prompts, drafts: drafts) else {
            return
          }
          Task { await model.answer(requestID: card.requestID, answers: answers) }
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
        .disabled(!isEnabled || InteractiveCardDecoder.answers(for: prompts, drafts: drafts) == nil)
        Button(Vocabulary.chatQuestionDismiss) {
          Task { await model.dismiss(requestID: card.requestID) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(!isEnabled)
      }
    } else {
      phaseLine
    }
  }

  private func promptView(_ prompt: QuestionPrompt) -> some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack(spacing: 6) {
        if let header = prompt.header, !header.isEmpty {
          Text(header)
            .font(.caption2.weight(.semibold))
            .padding(.horizontal, 7)
            .padding(.vertical, 2)
            .foregroundStyle(AgnesTheme.selectedInk)
            .background(AgnesTheme.assistantSoft, in: Capsule())
        }
        Text(prompt.question)
          .font(AgnesTheme.font(size: 14, weight: .medium))
          .foregroundStyle(AgnesTheme.text)
        if prompt.multiSelect {
          Text(Vocabulary.chatQuestionSelectAll)
            .font(.caption)
            .foregroundStyle(AgnesTheme.textMuted)
        }
      }
      LazyVGrid(columns: [GridItem(.adaptive(minimum: 150), spacing: 8)], alignment: .leading, spacing: 8) {
        ForEach(prompt.options) { option in
          optionButton(option, prompt: prompt)
        }
        if prompt.allowsOther {
          TextField(Vocabulary.chatQuestionOtherPlaceholder, text: otherBinding(prompt))
            .textFieldStyle(.roundedBorder)
            .disabled(!isEnabled)
            .accessibilityLabel(Vocabulary.chatQuestionOther)
        }
      }
    }
  }

  private func optionButton(_ option: QuestionOption, prompt: QuestionPrompt) -> some View {
    let selected = drafts[prompt.index]?.selected.contains(option.label) == true
    return Button {
      toggle(option.label, prompt: prompt)
    } label: {
      VStack(alignment: .leading, spacing: 2) {
        Text(option.label)
          .font(AgnesTheme.font(size: 13, weight: .medium))
          .foregroundStyle(selected ? AgnesTheme.selectedInk : AgnesTheme.text)
        if let description = option.description, !description.isEmpty {
          Text(description)
            .font(.caption)
            .foregroundStyle(AgnesTheme.textMuted)
            .lineLimit(2)
        }
      }
      .padding(.horizontal, 10)
      .padding(.vertical, 6)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(
        selected ? AgnesTheme.actionTint : AgnesTheme.surfaceMuted,
        in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius)
      )
      .overlay(
        RoundedRectangle(cornerRadius: AgnesTheme.rowRadius)
          .strokeBorder(selected ? AgnesTheme.action : AgnesTheme.border)
      )
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .disabled(!isEnabled)
    .help(option.description ?? option.label)
    .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
  }

  private func toggle(_ label: String, prompt: QuestionPrompt) {
    var draft = drafts[prompt.index] ?? QuestionAnswerDraft()
    if prompt.multiSelect {
      if let index = draft.selected.firstIndex(of: label) {
        draft.selected.remove(at: index)
      } else {
        draft.selected.append(label)
      }
    } else {
      let wasSelected = draft.selected.contains(label)
      draft.selected = wasSelected ? [] : [label]
      draft.other = ""
    }
    drafts[prompt.index] = draft
  }

  private func otherBinding(_ prompt: QuestionPrompt) -> Binding<String> {
    Binding(
      get: { drafts[prompt.index]?.other ?? "" },
      set: { text in
        var draft = drafts[prompt.index] ?? QuestionAnswerDraft()
        draft.other = String(text.prefix(2000))
        if !prompt.multiSelect, !text.trimmingCharacters(in: .whitespaces).isEmpty {
          draft.selected = []
        }
        drafts[prompt.index] = draft
      })
  }

  @ViewBuilder
  private var phaseLine: some View {
    switch card.phase {
    case .sending:
      HStack(spacing: 6) {
        ProgressView().controlSize(.small)
        Text(Vocabulary.chatCardSending).font(.caption).foregroundStyle(AgnesTheme.textMuted)
      }
    case .delivered:
      Text(Vocabulary.chatCardDelivered).font(.caption).foregroundStyle(AgnesTheme.textMuted)
    case .uncertain:
      EmptyView()
    case .expired:
      resolvedBadge(Vocabulary.chatCardExpired, answered: false)
    case .retired:
      resolvedBadge(Vocabulary.chatCardRetired, answered: false)
    case .deliveryFailed:
      resolvedBadge(Vocabulary.chatCardDeliveryFailed, answered: false)
    case .awaiting, .resolved:
      EmptyView()
    }
  }

  private func resolvedLine(_ verb: String, allowed: Bool, detail: String) -> some View {
    Label(
      Vocabulary.chatApprovalResolved(outcome: verb, question: detail.trimmingCharacters(in: CharacterSet(charactersIn: "?"))),
      systemImage: allowed ? "checkmark.circle" : "xmark.circle"
    )
    .font(AgnesTheme.bodyFont)
    .foregroundStyle(allowed ? AgnesTheme.successInk : AgnesTheme.textSecondary)
  }

  private func resolvedBadge(_ text: String, answered: Bool) -> some View {
    Text(text)
      .font(.caption.weight(.semibold))
      .padding(.horizontal, 8)
      .padding(.vertical, 2)
      .foregroundStyle(answered ? AgnesTheme.successInk : AgnesTheme.textSecondary)
      .background(answered ? AgnesTheme.successBackground : AgnesTheme.surfaceSunken, in: Capsule())
  }

  static func isAllowed(_ decision: String) -> Bool {
    decision == ApprovalDecision.allow.rawValue || decision == ApprovalDecision.allowSession.rawValue
  }

  static func approvalOutcome(_ decision: String) -> String {
    switch decision {
    case ApprovalDecision.allow.rawValue: Vocabulary.chatApprovalYouAllowed
    case ApprovalDecision.allowSession.rawValue: Vocabulary.chatApprovalYouAllowedSession
    case ApprovalDecision.deny.rawValue: Vocabulary.chatApprovalYouDeclined
    case "timeout": Vocabulary.chatCardExpired
    case "unattended": Vocabulary.chatApprovalUnattended
    default: Vocabulary.chatCardRetired
    }
  }

  static func questionOutcome(_ decision: String) -> String {
    switch decision {
    case "answered": Vocabulary.chatQuestionAnswered
    case "dismissed": Vocabulary.chatQuestionDismissed
    case "timeout": Vocabulary.chatCardExpired
    case "unattended": Vocabulary.chatApprovalUnattended
    default: Vocabulary.chatCardRetired
    }
  }
}

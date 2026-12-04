import AgnesCore
import SwiftUI

struct CardView: View {
  let card: InteractiveCard
  let model: ConversationModel
  @State private var drafts: [Int: QuestionAnswerDraft] = [:]

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      Text(eyebrow)
        .font(.caption.weight(.semibold))
        .foregroundStyle(Paper.infoInk)
        .textCase(.uppercase)
      switch card.kind {
      case .approval(let request): approvalBody(request)
      case .question(let prompts): questionBody(prompts)
      }
      if let status = statusText {
        Text(status)
          .font(.footnote)
          .foregroundStyle(Paper.textSecondary)
      }
      if let notice = card.notice {
        Text(notice)
          .font(.footnote)
          .foregroundStyle(Paper.warnInk)
      }
    }
    .padding(14)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(RoundedRectangle(cornerRadius: 14).fill(Paper.surface))
    .overlay(RoundedRectangle(cornerRadius: 14).stroke(Paper.border))
    .accessibilityElement(children: .contain)
  }

  private var eyebrow: String {
    switch card.kind {
    case .approval: Vocabulary.chatApprovalEyebrow(brand: PhoneText.brand)
    case .question(let prompts):
      prompts.count > 1
        ? Vocabulary.chatQuestionsEyebrow(brand: PhoneText.brand)
        : Vocabulary.chatQuestionEyebrow(brand: PhoneText.brand)
    }
  }

  private var statusText: String? {
    switch card.phase {
    case .awaiting: nil
    case .sending: Vocabulary.chatCardSending
    case .delivered: Vocabulary.chatCardDelivered
    case .uncertain: card.notice == nil ? Vocabulary.chatCardDeliveryUnconfirmed : nil
    case .resolved(let decision, let answers): resolvedText(decision: decision, answers: answers)
    case .deliveryFailed: Vocabulary.chatCardDeliveryFailed
    case .expired: Vocabulary.chatCardExpired
    case .retired: Vocabulary.chatCardRetired
    }
  }

  private func resolvedText(decision: String, answers: [String: String]) -> String {
    if card.isApproval {
      switch decision {
      case ApprovalDecision.allow.rawValue: return Vocabulary.chatApprovalYouAllowed
      case ApprovalDecision.allowSession.rawValue: return Vocabulary.chatApprovalYouAllowedSession
      case ApprovalDecision.deny.rawValue: return Vocabulary.chatApprovalYouDeclined
      default: return Vocabulary.chatApprovalUnattended
      }
    }
    if decision == "dismissed" { return Vocabulary.chatQuestionDismissed }
    let joined = answers.sorted { $0.key < $1.key }.map(\.value).joined(separator: "; ")
    return joined.isEmpty ? Vocabulary.chatQuestionAnswered : "\(Vocabulary.chatQuestionAnswered): \(joined)"
  }

  static let commandLimit = 300

  @ViewBuilder
  private func approvalBody(_ request: ApprovalRequest) -> some View {
    if let agent = model.agentName, !agent.isEmpty {
      fact(PhoneText.approvalAgent, agent)
    }
    if let tool = request.tool, !tool.isEmpty, request.plan == nil {
      fact(PhoneText.approvalTool, ToolSteps.humanize(tool))
    }
    if let plan = request.plan {
      Text(Vocabulary.chatApprovalPlanQuestion).font(.headline)
      MarkdownBlocksView(text: plan)
    } else if let preview = request.preview {
      Text(PhoneText.approvalWhatHappens).font(.headline)
      Text(preview).font(.subheadline)
    } else if let command = request.command {
      Text(Vocabulary.chatApprovalRunCommand).font(.headline)
      ScrollView(.horizontal, showsIndicators: false) {
        Text(ApprovalRequest.cut(command, limit: Self.commandLimit))
          .font(.system(.footnote, design: .monospaced))
          .padding(8)
      }
      .background(RoundedRectangle(cornerRadius: 8).fill(Paper.surfaceMuted))
    } else if let tool = request.tool {
      Text(Vocabulary.chatApprovalUseTool(brand: PhoneText.brand, tool: ToolSteps.humanize(tool)))
        .font(.headline)
    } else {
      Text(Vocabulary.chatApprovalContinue(brand: PhoneText.brand)).font(.headline)
    }
    if let reason = request.reason, !reason.isEmpty {
      fact(PhoneText.approvalReason, reason)
    }
    if card.phase.acceptsInput {
      ViewThatFits(in: .horizontal) {
        HStack { approvalButtons }
        VStack(alignment: .leading) { approvalButtons }
      }
    }
  }

  private func fact(_ label: String, _ value: String) -> some View {
    VStack(alignment: .leading, spacing: 2) {
      Text(label)
        .font(.caption)
        .foregroundStyle(Paper.textMuted)
      Text(value)
        .font(.subheadline)
        .foregroundStyle(Paper.textSecondary)
    }
    .accessibilityElement(children: .combine)
  }

  @ViewBuilder
  private var approvalButtons: some View {
    Button(Vocabulary.chatApprovalAllow) {
      model.answerApproval(requestID: card.requestID, decision: .allow)
    }
    .buttonStyle(.borderedProminent)
    .tint(Paper.actionFill)
    if card.isApproval, case .approval(let request) = card.kind, request.plan == nil {
      Button(Vocabulary.chatApprovalAllowSession) {
        model.answerApproval(requestID: card.requestID, decision: .allowSession)
      }
      .buttonStyle(.bordered)
    }
    Button(Vocabulary.chatApprovalDeny, role: .destructive) {
      model.answerApproval(requestID: card.requestID, decision: .deny)
    }
    .buttonStyle(.bordered)
  }

  @ViewBuilder
  private func questionBody(_ prompts: [QuestionPrompt]) -> some View {
    ForEach(prompts) { prompt in
      VStack(alignment: .leading, spacing: 6) {
        if let header = prompt.header, !header.isEmpty {
          Text(header)
            .font(.caption)
            .foregroundStyle(Paper.textMuted)
        }
        Text(prompt.question).font(.headline)
        if prompt.multiSelect {
          Text(Vocabulary.chatQuestionSelectAll)
            .font(.caption)
            .foregroundStyle(Paper.textMuted)
        }
        ForEach(prompt.options) { option in
          optionButton(prompt: prompt, option: option)
        }
        if prompt.allowsOther, card.phase.acceptsInput {
          TextField(
            Vocabulary.chatQuestionOtherPlaceholder,
            text: Binding(
              get: { drafts[prompt.index]?.other ?? "" },
              set: { drafts[prompt.index, default: QuestionAnswerDraft()].other = $0 }),
            axis: .vertical
          )
          .textFieldStyle(.roundedBorder)
          .accessibilityLabel(Vocabulary.chatQuestionOther)
        }
      }
    }
    if card.phase.acceptsInput {
      HStack {
        Button(Vocabulary.chatQuestionSubmit) {
          if let answers = InteractiveCardDecoder.answers(for: prompts, drafts: drafts) {
            model.answerQuestion(requestID: card.requestID, answers: answers)
          }
        }
        .buttonStyle(.borderedProminent)
        .tint(Paper.actionFill)
        .disabled(InteractiveCardDecoder.answers(for: prompts, drafts: drafts) == nil)
        Button(Vocabulary.chatQuestionDismiss) {
          model.dismissQuestion(requestID: card.requestID)
        }
        .buttonStyle(.bordered)
      }
    }
  }

  private func optionButton(prompt: QuestionPrompt, option: QuestionOption) -> some View {
    let selected = drafts[prompt.index]?.selected.contains(option.label) ?? false
    return Button {
      var draft = drafts[prompt.index] ?? QuestionAnswerDraft()
      if prompt.multiSelect {
        if selected { draft.selected.removeAll { $0 == option.label } } else { draft.selected.append(option.label) }
      } else {
        draft.selected = selected ? [] : [option.label]
      }
      drafts[prompt.index] = draft
    } label: {
      HStack(alignment: .top, spacing: 8) {
        Image(systemName: selected ? "checkmark.circle.fill" : "circle")
          .foregroundStyle(selected ? Paper.actionFill : Paper.textMuted)
        VStack(alignment: .leading, spacing: 2) {
          Text(option.label).foregroundStyle(Paper.text)
          if let description = option.description, !description.isEmpty {
            Text(description)
              .font(.caption)
              .foregroundStyle(Paper.textSecondary)
          }
        }
        Spacer(minLength: 0)
      }
      .padding(8)
      .background(RoundedRectangle(cornerRadius: 8).fill(selected ? Paper.actionTint : Paper.surfaceMuted))
    }
    .buttonStyle(.plain)
    .disabled(!card.phase.acceptsInput)
    .accessibilityAddTraits(selected ? .isSelected : [])
  }
}

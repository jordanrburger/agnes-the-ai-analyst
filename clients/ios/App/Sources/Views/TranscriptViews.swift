import AgnesCore
import SwiftUI

struct TranscriptBlockView: View {
  let block: ToolSteps.Block
  let model: ConversationModel

  var body: some View {
    switch block {
    case .steps(_, let steps):
      VStack(alignment: .leading, spacing: 8) {
        StepsView(steps: steps)
        ForEach(artifactResults(steps)) { artifact in
          ArtifactResultCard(artifact: artifact)
        }
      }
      .readableWidth()
    case .item(let item):
      switch item.kind {
      case .user:
        UserMessageView(item: item).readableWidth()
      case .agent:
        AgentAnswerView(item: item, suggestions: model.suggestionItemID == item.id, model: model)
      case .activity:
        Text(item.text)
          .font(.footnote)
          .foregroundStyle(Paper.textMuted)
          .readableWidth()
      case .card:
        if let card = item.card {
          CardView(card: card, model: model).readableWidth()
        }
      case .note:
        EmptyView()
      }
    }
  }

  private func artifactResults(_ steps: [ToolSteps.Step]) -> [ArtifactResult] {
    var seen = Set<String>()
    return steps.compactMap { step in
      guard let result = AnswerExtras.artifactResult(tool: step.name, args: step.call, result: step.result),
        seen.insert(result.id + "-\(result.version)").inserted
      else { return nil }
      return result
    }
  }
}

struct AgentAnswerView: View {
  let item: TranscriptItem
  let suggestions: Bool
  let model: ConversationModel

  var body: some View {
    let files = item.isOpen ? [] : AnswerExtras.files(item.raw?["files"])
    let claims = item.isOpen ? [] : AnswerExtras.claims(item.raw?["sources"])
    VStack(alignment: .leading, spacing: 10) {
      if !item.text.isEmpty {
        MarkdownBlocksView(text: item.text, streaming: item.isOpen, answer: true)
          .frame(maxWidth: .infinity, alignment: .leading)
      }
      if !files.isEmpty {
        FileChipsView(files: files).readableWidth()
      }
      if !claims.isEmpty {
        ProvenanceFooter(claims: claims).readableWidth()
      }
      if suggestions {
        SuggestionChips(actions: item.actions) { model.sendSuggestion($0) }
          .readableWidth()
      }
    }
  }
}

struct StepsView: View {
  let steps: [ToolSteps.Step]
  @State private var expanded = false

  var body: some View {
    DisclosureGroup(isExpanded: $expanded) {
      VStack(alignment: .leading, spacing: 8) {
        ForEach(steps) { step in
          VStack(alignment: .leading, spacing: 2) {
            Text(step.title)
              .font(.footnote.weight(.semibold))
              .foregroundStyle(Paper.textSecondary)
            if let summary = Self.summary(step.result) {
              Text(summary)
                .font(.caption.monospaced())
                .foregroundStyle(Paper.textMuted)
                .lineLimit(4)
            }
          }
          .accessibilityElement(children: .combine)
        }
      }
      .padding(.top, 6)
    } label: {
      Label(PhoneText.steps(steps.count), systemImage: "wrench.and.screwdriver")
        .font(.footnote)
        .foregroundStyle(Paper.textMuted)
    }
    .padding(.horizontal, 12)
    .padding(.vertical, 8)
    .background(RoundedRectangle(cornerRadius: 10).fill(Paper.surfaceMuted))
  }

  static func summary(_ value: JSONValue?) -> String? {
    guard let value, !value.isNull else { return nil }
    let text = value.stringValue ?? value.prettyPrinted
    let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return nil }
    return trimmed.count > 400 ? String(trimmed.prefix(400)) + "…" : trimmed
  }
}

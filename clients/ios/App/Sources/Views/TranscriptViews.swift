import AgnesCore
import SwiftUI

struct TranscriptBlockView: View {
  let block: ToolSteps.Block
  let model: ConversationModel

  var body: some View {
    switch block {
    case .steps(_, let steps):
      StepsView(steps: steps)
    case .item(let item):
      switch item.kind {
      case .user:
        HStack {
          Spacer(minLength: 48)
          Text(item.text)
            .textSelection(.enabled)
            .foregroundStyle(Paper.text)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(RoundedRectangle(cornerRadius: 16).fill(Paper.userBubble))
            .overlay(RoundedRectangle(cornerRadius: 16).stroke(Paper.border))
            .opacity(item.isUnconfirmed ? 0.65 : 1)
        }
        .accessibilityElement(children: .combine)
        .accessibilityLabel("You: \(item.text)")
      case .agent:
        if !item.text.isEmpty {
          MarkdownBlocksView(text: item.text)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
      case .activity:
        Text(item.text)
          .font(.footnote)
          .foregroundStyle(Paper.textMuted)
      case .card:
        if let card = item.card {
          CardView(card: card, model: model)
        }
      case .note:
        EmptyView()
      }
    }
  }
}

struct MarkdownBlocksView: View {
  let text: String

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      ForEach(Array(AgentMarkdownParser.parse(text).enumerated()), id: \.offset) { _, block in
        view(for: block)
      }
    }
    .foregroundStyle(Paper.text)
    .textSelection(.enabled)
  }

  @ViewBuilder
  private func view(for block: AgentMarkdownBlock) -> some View {
    switch block {
    case .heading(let level, let text):
      Text(AgentInlineMarkdown.attributedString(for: text))
        .font(level <= 1 ? .title2.bold() : level == 2 ? .title3.bold() : .headline)
        .accessibilityAddTraits(.isHeader)
    case .paragraph(let text):
      Text(AgentInlineMarkdown.attributedString(for: text))
        .fixedSize(horizontal: false, vertical: true)
    case .list(let ordered, let items):
      VStack(alignment: .leading, spacing: 4) {
        ForEach(Array(items.enumerated()), id: \.offset) { index, item in
          HStack(alignment: .firstTextBaseline, spacing: 6) {
            Text(ordered ? "\(item.ordinal ?? index + 1)." : "•")
              .foregroundStyle(Paper.textSecondary)
            Text(AgentInlineMarkdown.attributedString(for: item.text))
              .fixedSize(horizontal: false, vertical: true)
          }
          .padding(.leading, CGFloat(item.level) * 16)
        }
      }
    case .quote(let text):
      HStack(alignment: .top, spacing: 8) {
        RoundedRectangle(cornerRadius: 1.5)
          .fill(Paper.assistant)
          .frame(width: 3)
        Text(AgentInlineMarkdown.attributedString(for: text))
          .foregroundStyle(Paper.textSecondary)
          .fixedSize(horizontal: false, vertical: true)
      }
    case .code(_, let content):
      ScrollView(.horizontal, showsIndicators: false) {
        Text(content)
          .font(.system(.footnote, design: .monospaced))
          .padding(10)
      }
      .background(RoundedRectangle(cornerRadius: 8).fill(Paper.surfaceMuted))
    case .table(let headers, let rows):
      ScrollView(.horizontal, showsIndicators: false) {
        Grid(alignment: .leading, horizontalSpacing: 12, verticalSpacing: 6) {
          GridRow {
            ForEach(Array(headers.enumerated()), id: \.offset) { _, header in
              Text(AgentInlineMarkdown.attributedString(for: header)).bold()
            }
          }
          Divider()
          ForEach(Array(rows.enumerated()), id: \.offset) { _, row in
            GridRow {
              ForEach(Array(row.enumerated()), id: \.offset) { _, cell in
                Text(AgentInlineMarkdown.attributedString(for: cell))
              }
            }
          }
        }
        .font(.footnote)
        .padding(10)
      }
      .background(RoundedRectangle(cornerRadius: 8).fill(Paper.surfaceMuted))
    case .divider:
      Divider()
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

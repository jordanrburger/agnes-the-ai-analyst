import AgnesCore
import SwiftUI
import UIKit

struct FlowLayout: Layout {
  var spacing: CGFloat = 6
  var alignment: HorizontalAlignment = .leading

  func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
    let rows = arrange(width: proposal.width ?? .infinity, subviews: subviews)
    let width = rows.map(\.width).max() ?? 0
    let height = rows.map(\.height).reduce(0, +) + spacing * CGFloat(max(rows.count - 1, 0))
    return CGSize(width: proposal.width ?? width, height: height)
  }

  func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
    var y = bounds.minY
    for row in arrange(width: bounds.width, subviews: subviews) {
      var x = alignment == .trailing ? bounds.maxX - row.width : bounds.minX
      for index in row.indices {
        let size = subviews[index].sizeThatFits(ProposedViewSize(width: bounds.width, height: nil))
        subviews[index].place(at: CGPoint(x: x, y: y), proposal: ProposedViewSize(width: min(size.width, bounds.width), height: size.height))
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
      let needed = current.indices.isEmpty ? itemWidth : current.width + spacing + itemWidth
      if needed > width, !current.indices.isEmpty {
        rows.append(current)
        current = Row()
      }
      current.width = current.indices.isEmpty ? itemWidth : current.width + spacing + itemWidth
      current.height = max(current.height, size.height)
      current.indices.append(index)
    }
    if !current.indices.isEmpty { rows.append(current) }
    return rows
  }
}

struct Chip: View {
  let text: String
  let systemImage: String
  var lineLimit: Int = 1

  var body: some View {
    HStack(alignment: .firstTextBaseline, spacing: 5) {
      Image(systemName: systemImage)
        .foregroundStyle(Paper.textMuted)
        .accessibilityHidden(true)
      Text(text)
        .lineLimit(lineLimit)
        .truncationMode(.tail)
    }
    .font(.footnote)
    .foregroundStyle(Paper.textSecondary)
    .padding(.horizontal, 10)
    .padding(.vertical, 5)
    .background(Capsule().fill(Paper.surfaceMuted))
    .overlay(Capsule().stroke(Paper.border))
  }
}

struct SuggestionChips: View {
  let actions: [String]
  let onPick: (String) -> Void

  var body: some View {
    FlowLayout(spacing: 8) {
      ForEach(Array(actions.enumerated()), id: \.offset) { _, action in
        Button {
          onPick(action)
        } label: {
          Text(action)
            .font(.footnote.weight(.medium))
            .multilineTextAlignment(.leading)
            .foregroundStyle(Paper.action)
            .padding(.horizontal, 12)
            .padding(.vertical, 7)
            .background(Capsule().fill(Paper.actionTint))
            .overlay(Capsule().stroke(Paper.border))
        }
        .buttonStyle(.plain)
      }
    }
    .accessibilityElement(children: .contain)
    .accessibilityLabel(ChatText.suggestions)
  }
}

struct ProvenanceFooter: View {
  let claims: [ClaimRow]
  @State private var open = false

  private var sources: [ClaimRow] { claims.filter { !$0.isAssumption } }
  private var assumptions: [ClaimRow] { claims.filter(\.isAssumption) }

  var body: some View {
    if !sources.isEmpty || !assumptions.isEmpty {
      VStack(alignment: .leading, spacing: 8) {
        Button {
          withAnimation(.easeOut(duration: 0.15)) { open.toggle() }
        } label: {
          HStack(spacing: 6) {
            Image(systemName: sources.isEmpty ? "lightbulb" : "cylinder")
            Text(summary)
            Image(systemName: open ? "chevron.up" : "chevron.down")
              .imageScale(.small)
          }
          .font(.footnote)
          .foregroundStyle(Paper.textMuted)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(ChatText.sources)
        .accessibilityValue(summary)
        if open {
          VStack(alignment: .leading, spacing: 10) {
            group(ChatText.usedToAnswer, sources.filter { $0.verified == true }, note: nil)
            group(ChatText.namedInAnswer, sources.filter { $0.verified == nil }, note: nil)
            group(ChatText.namedNotChecked, sources.filter { $0.verified == false }, note: ChatText.notCheckedNote)
            if !assumptions.isEmpty {
              VStack(alignment: .leading, spacing: 6) {
                Text(ChatText.assumptions)
                  .font(.caption.weight(.semibold))
                  .foregroundStyle(Paper.textSecondary)
                ForEach(assumptions) { claim in
                  VStack(alignment: .leading, spacing: 2) {
                    Text(claim.ref)
                      .font(.footnote)
                      .foregroundStyle(Paper.text)
                    Text(
                      [claim.origin.flatMap { ChatText.originLabels[$0] } ?? ChatText.originNotStated, claim.why ?? ""]
                        .filter { !$0.isEmpty }.joined(separator: " · ")
                    )
                    .font(.caption)
                    .foregroundStyle(Paper.textMuted)
                  }
                  .accessibilityElement(children: .combine)
                }
              }
            }
          }
          .padding(10)
          .frame(maxWidth: .infinity, alignment: .leading)
          .background(RoundedRectangle(cornerRadius: 8).fill(Paper.surfaceMuted))
        }
      }
    }
  }

  private var summary: String {
    let unchecked = sources.filter { $0.verified == false }.count
    let judged = assumptions.filter { $0.origin == "judgment" }.count
    var parts: [String] = []
    if !sources.isEmpty { parts.append(ChatText.count(sources.count, "source", "sources")) }
    if unchecked > 0 { parts.append(ChatText.notChecked(unchecked)) }
    if !assumptions.isEmpty { parts.append(ChatText.count(assumptions.count, "assumption", "assumptions")) }
    if judged > 0 { parts.append(ChatText.onOwnJudgment(judged)) }
    return parts.joined(separator: " · ")
  }

  @ViewBuilder
  private func group(_ title: String, _ rows: [ClaimRow], note: String?) -> some View {
    if !rows.isEmpty {
      VStack(alignment: .leading, spacing: 6) {
        Text(title)
          .font(.caption.weight(.semibold))
          .foregroundStyle(Paper.textSecondary)
        if let note {
          Text(note)
            .font(.caption)
            .foregroundStyle(Paper.textMuted)
        }
        ForEach(rows) { claim in
          HStack(alignment: .firstTextBaseline, spacing: 6) {
            Image(systemName: icon(claim.kind))
              .foregroundStyle(Paper.textMuted)
              .accessibilityHidden(true)
            Text(claim.label)
              .font(.footnote)
              .foregroundStyle(Paper.text)
            Text(claim.kindWord)
              .font(.caption)
              .foregroundStyle(Paper.textMuted)
          }
          .accessibilityElement(children: .combine)
        }
      }
    }
  }

  private func icon(_ kind: String) -> String {
    switch kind {
    case "table": "tablecells"
    case "metric": "chart.bar"
    case "glossary": "book"
    case "document": "doc.text"
    case "artifact": "doc.richtext"
    case "memory": "brain"
    case "decision": "checkmark.seal"
    default: "circle"
    }
  }
}

struct SharedFile: Identifiable {
  let id = UUID()
  let url: URL
}

struct ActivitySheet: UIViewControllerRepresentable {
  let url: URL

  func makeUIViewController(context: Context) -> UIActivityViewController {
    let controller = UIActivityViewController(activityItems: [url], applicationActivities: nil)
    let file = url
    controller.completionWithItemsHandler = { _, _, _, _ in AgnesAPI.removeShareFolder(of: file) }
    return controller
  }

  func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}

struct FileChipsView: View {
  let files: [MessageFile]
  @Environment(\.chat) private var chat
  @State private var busy: String?
  @State private var error: String?
  @State private var shared: SharedFile?
  @State private var sharedURL: URL?

  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      HStack(spacing: 6) {
        Image(systemName: "doc.text")
          .accessibilityHidden(true)
        Text(ChatText.count(files.count, "file", "files"))
          .font(.footnote.weight(.semibold))
        Text("· " + ChatText.madeInAnswer)
          .font(.footnote)
      }
      .foregroundStyle(Paper.textMuted)
      ForEach(files) { file in
        Button {
          download(file)
        } label: {
          HStack(spacing: 10) {
            Text(file.kind)
              .font(.caption2.weight(.bold).monospaced())
              .foregroundStyle(Paper.textSecondary)
              .frame(width: 44, height: 32)
              .background(RoundedRectangle(cornerRadius: 6).fill(Paper.surfaceMuted))
            VStack(alignment: .leading, spacing: 2) {
              Text(file.name)
                .font(.subheadline)
                .foregroundStyle(Paper.text)
                .lineLimit(1)
                .truncationMode(.middle)
              if !file.meta.isEmpty {
                Text(file.meta)
                  .font(.caption)
                  .foregroundStyle(Paper.textMuted)
              }
            }
            Spacer(minLength: 8)
            if busy == file.id {
              ProgressView()
            } else {
              Image(systemName: "square.and.arrow.down")
                .foregroundStyle(Paper.action)
            }
          }
          .padding(10)
          .background(RoundedRectangle(cornerRadius: 10).fill(Paper.surface))
          .overlay(RoundedRectangle(cornerRadius: 10).stroke(Paper.border))
        }
        .buttonStyle(.plain)
        .disabled(busy != nil)
        .accessibilityLabel(file.name)
        .accessibilityValue(busy == file.id ? ChatText.downloading : file.meta)
      }
      if let error {
        Text(error)
          .font(.footnote)
          .foregroundStyle(Paper.dangerInk)
      }
    }
    .sheet(item: $shared, onDismiss: { removeShared() }) { file in
      ActivitySheet(url: file.url)
    }
  }

  private func removeShared() {
    if let sharedURL { AgnesAPI.removeShareFolder(of: sharedURL) }
    sharedURL = nil
  }

  private func download(_ file: MessageFile) {
    guard let api = chat.api, let sessionID = chat.sessionID else { return }
    busy = file.id
    error = nil
    Task {
      do {
        let url = try await api.downloadSessionFile(sessionID: sessionID, path: file.path, name: file.name)
        sharedURL = url
        shared = SharedFile(url: url)
      } catch {
        self.error = ChatText.downloadFailed
      }
      busy = nil
    }
  }
}

struct ArtifactResultCard: View {
  let artifact: ArtifactResult
  @Environment(\.pushArtifact) private var push

  var body: some View {
    Button {
      push?(ArtifactRoute(id: artifact.id, title: artifact.title))
    } label: {
      HStack(spacing: 10) {
        Image(systemName: "doc.richtext")
          .font(.title3)
          .foregroundStyle(Paper.kindPageMark)
          .frame(width: 36, height: 36)
          .background(RoundedRectangle(cornerRadius: 8).fill(Paper.kindPageSoft))
          .accessibilityHidden(true)
        VStack(alignment: .leading, spacing: 2) {
          Text(artifact.title)
            .font(.subheadline.weight(.semibold))
            .foregroundStyle(Paper.text)
            .lineLimit(2)
          Text(artifact.meta)
            .font(.caption)
            .foregroundStyle(Paper.textMuted)
        }
        Spacer(minLength: 8)
        Text(ChatText.open)
          .font(.footnote.weight(.semibold))
          .foregroundStyle(Paper.action)
      }
      .padding(12)
      .background(RoundedRectangle(cornerRadius: 12).fill(Paper.surface))
      .overlay(RoundedRectangle(cornerRadius: 12).stroke(Paper.border))
    }
    .buttonStyle(.plain)
    .disabled(push == nil)
    .accessibilityLabel(artifact.title)
    .accessibilityValue(artifact.meta)
    .accessibilityHint(ChatText.open)
  }
}

struct ConversationArtifactsStrip: View {
  let artifacts: [ConversationArtifactRow]
  @Environment(\.pushArtifact) private var push

  var body: some View {
    ScrollView(.horizontal, showsIndicators: false) {
      HStack(spacing: 8) {
        ForEach(artifacts) { artifact in
          Button {
            push?(ArtifactRoute(id: artifact.id, title: artifact.title))
          } label: {
            Chip(
              text: [artifact.title, artifact.version.map { "v\($0)" } ?? ""].filter { !$0.isEmpty }
                .joined(separator: " · "),
              systemImage: "doc.richtext")
          }
          .buttonStyle(.plain)
          .disabled(push == nil)
        }
      }
      .padding(.horizontal, 12)
      .padding(.vertical, 6)
    }
    .accessibilityElement(children: .contain)
    .accessibilityLabel(ChatText.artifactsInConversation)
  }
}

struct UserMessageView: View {
  let item: TranscriptItem

  var body: some View {
    let blocks = UserBlocks.parse(item.text)
    HStack {
      Spacer(minLength: 48)
      VStack(alignment: .trailing, spacing: 6) {
        if blocks.hasChips {
          FlowLayout(spacing: 6, alignment: .trailing) {
            ForEach(Array(blocks.artifacts.enumerated()), id: \.offset) { _, title in
              Chip(text: title, systemImage: "doc.richtext")
            }
            if let run = blocks.run { Chip(text: run, systemImage: "clock.arrow.circlepath") }
            if let about = blocks.about {
              Chip(text: about.label, systemImage: about.kind == "meeting" ? "calendar" : "checklist")
            }
            if let context = blocks.askContext { Chip(text: context.label, systemImage: icon(context.kind)) }
            if let view = blocks.view { Chip(text: view.title, systemImage: "eye") }
            ForEach(Array(blocks.files.enumerated()), id: \.offset) { _, name in
              Chip(text: name, systemImage: "paperclip")
            }
          }
          if let quote = blocks.quote {
            Chip(text: quote, systemImage: "text.quote", lineLimit: 3)
          }
        }
        if !blocks.question.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
          Text(blocks.question)
            .textSelection(.enabled)
            .foregroundStyle(Paper.text)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(RoundedRectangle(cornerRadius: 16).fill(Paper.userBubble))
            .overlay(RoundedRectangle(cornerRadius: 16).stroke(Paper.border))
        }
      }
      .opacity(item.isUnconfirmed ? 0.65 : 1)
    }
    .accessibilityElement(children: .combine)
    .accessibilityLabel("You: \(spoken(blocks))")
  }

  private func spoken(_ blocks: UserBlocks) -> String {
    var parts = blocks.artifacts
    if let run = blocks.run { parts.append(run) }
    if let about = blocks.about { parts.append(about.label) }
    if let context = blocks.askContext { parts.append(context.label) }
    if let view = blocks.view { parts.append(view.title) }
    parts += blocks.files
    if let quote = blocks.quote { parts.append(quote) }
    parts.append(blocks.question)
    return parts.filter { !$0.isEmpty }.joined(separator: ", ")
  }

  private func icon(_ kind: String) -> String {
    switch kind {
    case "artifact", "code": "doc.richtext"
    case "agent": "person.crop.circle"
    case "table": "tablecells"
    case "collection": "folder"
    case "document": "doc.text"
    case "metric": "chart.bar"
    default: "tag"
    }
  }
}

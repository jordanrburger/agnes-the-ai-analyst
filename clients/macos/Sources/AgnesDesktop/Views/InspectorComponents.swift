import SwiftUI

/// Inspector building blocks shared by the one-shot runs screen and the chat
/// screen. Moved out of `ChatWorkspaceView.swift` unchanged — same visuals,
/// wider visibility.
struct InspectorHeading: View {
  let title: String
  let subtitle: String

  var body: some View {
    VStack(alignment: .leading, spacing: 3) {
      Text(title)
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)
      Text(subtitle)
        .font(.caption2.monospaced())
        .foregroundStyle(AgnesTheme.textMuted)
        .textSelection(.enabled)
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }
}

struct InspectorMetric: View {
  let label: String
  let value: String

  var body: some View {
    HStack(alignment: .firstTextBaseline) {
      Text(label)
        .foregroundStyle(AgnesTheme.textMuted)
      Spacer()
      Text(value)
        .font(.caption.monospaced())
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.trailing)
        .textSelection(.enabled)
    }
    .font(.caption)
  }
}

struct InspectorEventRow: View {
  let event: AgentRunEvent

  var body: some View {
    HStack(alignment: .top, spacing: 9) {
      Image(systemName: icon)
        .foregroundStyle(color)
        .frame(width: 16)
      VStack(alignment: .leading, spacing: 2) {
        Text(event.title)
          .font(.caption.weight(.semibold))
          .foregroundStyle(AgnesTheme.text)
        if let detail = event.detail {
          Text(detail)
            .font(.caption2.monospaced())
            .foregroundStyle(AgnesTheme.textMuted)
            .lineLimit(3)
            .textSelection(.enabled)
        }
      }
      Spacer(minLength: 0)
      Text("#\(event.sequence)")
        .font(.caption2.monospacedDigit())
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }

  private var icon: String {
    switch event.type {
    case "TOOL_CALL_START": "wrench.and.screwdriver"
    case "TOOL_CALL_END": "checkmark.circle"
    case "RUN_ERROR": "exclamationmark.triangle"
    case "RUN_FINISHED": "flag.checkered"
    default: "circle.fill"
    }
  }

  private var color: Color {
    switch event.type {
    case "RUN_ERROR": .red
    case "RUN_FINISHED", "TOOL_CALL_END": .green
    case "TOOL_CALL_START": AgnesTheme.action
    default: AgnesTheme.textMuted
    }
  }
}

struct CodeBlock: View {
  let text: String

  var body: some View {
    ScrollView([.horizontal, .vertical]) {
      Text(text)
        .font(AgnesTheme.monoFont(size: 11, relativeTo: .caption))
        .foregroundStyle(Color(red: 203 / 255, green: 213 / 255, blue: 225 / 255))
        .textSelection(.enabled)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
    }
    .background(Color(red: 15 / 255, green: 23 / 255, blue: 42 / 255))
    .clipShape(RoundedRectangle(cornerRadius: 9))
    .overlay { RoundedRectangle(cornerRadius: 9).stroke(Color.white.opacity(0.08)) }
  }
}

/// Formats a `TranscriptItem`'s raw payload lazily, off the main actor, the
/// first time this view actually appears — not when the record landed
/// (final review, finding 4). `TranscriptItem.raw` stores the payload
/// untouched; this is the one place `JSONValue.prettyPrinted` gets called for
/// it, and only once per item (the result is cached in `@State`).
struct LazyRawJSONView: View {
  let raw: JSONValue

  @State private var formatted: String?

  var body: some View {
    Group {
      if let formatted {
        CodeBlock(text: formatted)
      } else {
        ProgressView()
          .frame(maxWidth: .infinity, alignment: .center)
          .task(id: raw) { await format() }
      }
    }
  }

  private func format() async {
    let value = raw
    let text = await Task.detached(priority: .userInitiated) { value.prettyPrinted }.value
    if !Task.isCancelled { formatted = text }
  }
}

struct InspectorEmpty: View {
  let icon: String
  let title: String
  let message: String

  var body: some View {
    VStack(spacing: 9) {
      Image(systemName: icon)
        .font(AgnesTheme.font(size: 25, weight: .regular, relativeTo: .title))
        .foregroundStyle(AgnesTheme.textMuted)
      Text(title)
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)
      Text(message)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
        .multilineTextAlignment(.center)
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .padding(24)
  }
}

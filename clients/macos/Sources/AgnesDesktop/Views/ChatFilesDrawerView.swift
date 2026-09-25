import AppKit
import SwiftUI

/// The Files drawer (spec 3.2/3.3/5.3): the open conversation's uploaded
/// files, always; its generated files, only with the `artifacts` capability
/// — otherwise the CLI-update note in its place.
struct ChatFilesDrawerView: View {
  @ObservedObject var chat: ChatModel
  let executable: URL?

  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      Text(Vocabulary.chatFiles)
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)

      if let error = chat.filesError {
        Text(error)
          .font(.caption)
          .foregroundStyle(.orange)
      }

      // Final review, M5: `SessionFilesResponse.truncated` — say so rather
      // than let a truncated listing read as complete.
      if chat.sessionFilesTruncated {
        Text(Vocabulary.desktopChatFilesTruncated)
          .font(.caption)
          .foregroundStyle(AgnesTheme.textMuted)
      }

      group(title: Vocabulary.chatFilesUploaded, files: chat.uploadedFiles)

      VStack(alignment: .leading, spacing: 8) {
        Text(Vocabulary.chatFilesGenerated)
          .font(.subheadline.weight(.semibold))
          .foregroundStyle(AgnesTheme.textMuted)
        if let notice = chat.generatedFilesNotice {
          Text(notice)
            .font(.caption)
            .foregroundStyle(AgnesTheme.textMuted)
        } else {
          ForEach(chat.generatedFiles) { file in
            fileRow(file)
          }
        }
      }

      // Spec §5: an unknown `group` is never dropped — it renders in its
      // own section, labelled by the wire value itself (Task 7 fix round 1,
      // Important 6).
      ForEach(otherFileGroups, id: \.label) { section in
        group(title: section.label, files: section.files)
      }
    }
    .padding(16)
    .frame(width: 320)
    // Re-listed whenever the open conversation changes, not only the CLI
    // path (review C5): the drawer stays open across a conversation switch.
    .task(id: FilesListingKey(executable: executable, conversationID: chat.sessionInfo?.sessionID)) {
      guard let executable else { return }
      await chat.refreshFiles(executable: executable)
    }
  }

  /// `chat.otherFiles` grouped by their own raw `groupLabel`, so two
  /// different unrecognised groups each get their own labelled section
  /// rather than being merged under one generic heading.
  private var otherFileGroups: [(label: String, files: [ConversationFile])] {
    let grouped = Dictionary(grouping: chat.otherFiles, by: \.groupLabel)
    return grouped.keys.sorted().map { (label: $0, files: grouped[$0] ?? []) }
  }

  private func group(title: String, files: [ConversationFile]) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(title)
        .font(.subheadline.weight(.semibold))
        .foregroundStyle(AgnesTheme.textMuted)
      ForEach(files) { file in
        fileRow(file)
      }
    }
  }

  private func fileRow(_ file: ConversationFile) -> some View {
    HStack(spacing: 8) {
      // Fix round 1, Minor 4: decorative — the file's own name carries the
      // meaning.
      Image(systemName: "doc")
        .foregroundStyle(AgnesTheme.textMuted)
        .accessibilityHidden(true)
      Text(file.name)
        .font(.caption)
        .lineLimit(1)
      Spacer(minLength: 8)
      Button {
        download(file)
      } label: {
        Image(systemName: "arrow.down.circle")
      }
      .buttonStyle(.plain)
      .disabled(executable == nil)
      .accessibilityLabel(Vocabulary.desktopFileDownload)
    }
  }

  private func download(_ file: ConversationFile) {
    guard let executable else { return }
    let panel = NSSavePanel()
    panel.nameFieldStringValue = file.name
    guard panel.runModal() == .OK, let destination = panel.url else { return }
    Task { await chat.download(file: file, to: destination, executable: executable) }
  }
}

/// What the Files drawer's listing depends on.
private struct FilesListingKey: Hashable {
  let executable: URL?
  let conversationID: String?
}

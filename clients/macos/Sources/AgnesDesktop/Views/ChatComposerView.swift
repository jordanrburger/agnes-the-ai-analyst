import AppKit
import SwiftUI

struct ChatComposerView: View {
  @ObservedObject var model: ChatModel
  /// Round 1, Important 4: the upload is no longer immediate — the panel
  /// only stages a URL, and the kind/table-name row below confirms it.
  @State private var pendingUploadURL: URL?
  @State private var uploadKind: ChatUploadKind = .data
  @State private var tableName = ""

  private var draft: Binding<String> {
    Binding(get: { model.currentState.draft }, set: { model.setDraft($0) })
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 9) {
      if !model.currentState.attachments.isEmpty {
        HStack(spacing: 8) {
          ForEach(model.currentState.attachments) { attachment in
            HStack(spacing: 5) {
              Image(systemName: "paperclip")
              Text(attachment.summary).font(.caption2).lineLimit(1)
              Button {
                model.removeAttachment(id: attachment.id)
              } label: {
                Image(systemName: "xmark.circle.fill")
              }
              .buttonStyle(.plain)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(AgnesTheme.surfaceMuted, in: Capsule())
          }
        }
      }

      if let pendingUploadURL {
        uploadConfirmationRow(for: pendingUploadURL)
      }

      HStack(alignment: .bottom, spacing: 9) {
        Button {
          chooseUpload()
        } label: {
          Image(systemName: "plus.circle")
        }
        .buttonStyle(.plain)
        // Round 1, Important 5: gated on `canIssueCommand` too — without it,
        // the `+` button stayed enabled while disconnected, opened the modal
        // panel, and the upload then silently no-op'd inside the model. A
        // disabled control is a better failure than that.
        .disabled(
          model.pending.upload != nil || model.currentState.isReadOnly || !model.canIssueCommand
        )
        .help(
          model.canIssueCommand
            ? "Upload a file into the conversation workspace"
            : SendBlockedReason.notConnected)

        TextEditor(text: draft)
          .font(.system(size: 13))
          .frame(minHeight: 44, maxHeight: 140)
          .padding(6)
          .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
          .overlay {
            RoundedRectangle(cornerRadius: AgnesTheme.controlRadius).stroke(AgnesTheme.border)
          }

        if model.turn.isActive {
          Button("Stop") { Task { await model.stop() } }
            .buttonStyle(AgnesSecondaryButtonStyle())
            .disabled(model.pending.cancel != nil)
        } else {
          // Every path — click, shortcut, chip — goes through `send()`, which
          // re-checks `canSend` after reserving the turn.
          Button("Send") { Task { await model.send() } }
            .buttonStyle(AgnesPrimaryButtonStyle())
            .keyboardShortcut(.return, modifiers: .command)
            .disabled(!model.canSend)
            .help(model.sendBlockedReason ?? "Send (\u{2318}\u{21A9})")
        }
      }

      // Round 1, Important 5: a disabled Send used to give no reason at all
      // — read-only and fatal already had banners, so "not connected" and "a
      // turn is still running" were exactly the unexplained common cases.
      if let reason = model.sendBlockedReason {
        Text(reason)
          .font(.caption2)
          .foregroundStyle(AgnesTheme.textMuted)
      }
    }
    .padding(14)
    .background(AgnesTheme.surface)
  }

  private func uploadConfirmationRow(for url: URL) -> some View {
    HStack(spacing: 8) {
      Image(systemName: "tray.and.arrow.up")
      Text(url.lastPathComponent)
        .font(.caption2)
        .lineLimit(1)
      // Round 1, Important 4: the spec calls for a user-changeable kind — the
      // panel only infers a starting value (`ChatUploadKind.inferred`).
      Picker("Kind", selection: $uploadKind) {
        ForEach(ChatUploadKind.allCases, id: \.self) { kind in
          Text(kind.title).tag(kind)
        }
      }
      .pickerStyle(.menu)
      .labelsHidden()
      .frame(width: 110)
      TextField("Table name (optional)", text: $tableName)
        .textFieldStyle(.roundedBorder)
        .frame(width: 170)
      Button("Upload") {
        let table = tableName.trimmingCharacters(in: .whitespacesAndNewlines)
        Task { await model.upload(url: url, kind: uploadKind, asTable: table.isEmpty ? nil : table) }
        pendingUploadURL = nil
        tableName = ""
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      Button("Cancel") {
        pendingUploadURL = nil
        tableName = ""
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
    }
    .padding(8)
    .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
  }

  private func chooseUpload() {
    let panel = NSOpenPanel()
    panel.title = "Upload to the conversation workspace"
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    guard panel.runModal() == .OK, let url = panel.url else { return }
    uploadKind = ChatUploadKind.inferred(for: url)
    tableName = ""
    pendingUploadURL = url
  }
}

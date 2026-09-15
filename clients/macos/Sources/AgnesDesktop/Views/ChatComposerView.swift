import AppKit
import SwiftUI

struct ChatComposerView: View {
  @ObservedObject var model: ChatModel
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

      HStack(alignment: .bottom, spacing: 9) {
        Button {
          chooseUpload()
        } label: {
          Image(systemName: "plus.circle")
        }
        .buttonStyle(.plain)
        .disabled(model.pending.upload != nil || model.currentState.isReadOnly)
        .help("Upload a file into the conversation workspace")

        TextEditor(text: draft)
          .font(.system(size: 13))
          .frame(minHeight: 44, maxHeight: 140)
          .padding(6)
          .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: 9))
          .overlay { RoundedRectangle(cornerRadius: 9).stroke(AgnesTheme.border) }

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
        }
      }
    }
    .padding(14)
    .background(AgnesTheme.surface)
  }

  private func chooseUpload() {
    let panel = NSOpenPanel()
    panel.title = "Upload to the conversation workspace"
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    guard panel.runModal() == .OK, let url = panel.url else { return }
    let kind = ChatUploadKind.inferred(for: url)
    let table = tableName.trimmingCharacters(in: .whitespacesAndNewlines)
    Task { await model.upload(url: url, kind: kind, asTable: table.isEmpty ? nil : table) }
  }
}

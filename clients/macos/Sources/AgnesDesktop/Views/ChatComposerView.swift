import AppKit
import SwiftUI

struct ChatComposerView: View {
  @ObservedObject var model: ChatModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  var isHero = false
  /// The upload is no longer immediate — the panel only stages a URL,
  /// and the kind/table-name row below confirms it.
  @State private var pendingUploadURL: URL?
  @State private var uploadKind: ChatUploadKind = .data
  @State private var tableName = ""
  @State private var isAgentMenuPresented = false
  @State private var agentFilterTerm = ""
  @FocusState private var isEditorFocused: Bool

  private var draft: Binding<String> {
    Binding(get: { model.currentState.draft }, set: { model.setDraft($0) })
  }

  private var radius: CGFloat {
    isHero ? AgnesTheme.heroComposerRadius : AgnesTheme.composerRadius
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 9) {
      if !model.currentState.attachments.isEmpty {
        HStack(spacing: 8) {
          ForEach(model.currentState.attachments) { attachment in
            HStack(spacing: 5) {
              // Decorative — the attachment's own summary text carries
              // the meaning.
              Image(systemName: "paperclip")
                .accessibilityHidden(true)
              Text(attachment.summary).font(.caption2).lineLimit(1)
              Button {
                model.removeAttachment(id: attachment.id)
              } label: {
                Image(systemName: "xmark.circle.fill")
              }
              .buttonStyle(.plain)
              .accessibilityLabel(Vocabulary.desktopAttachmentRemove)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .background(AgnesTheme.assistantSoft, in: Capsule())
          }
        }
      }

      if let pendingUploadURL {
        uploadConfirmationRow(for: pendingUploadURL)
      }

      composerPill

      // A disabled Send used to give no reason at all — read-only and fatal
      // already had banners, so "not connected" and "a turn is still
      // running" were exactly the unexplained common cases.
      if let reason = model.sendBlockedReason {
        Text(reason)
          .font(.caption2)
          .foregroundStyle(AgnesTheme.textMuted)
          .padding(.horizontal, 12)
      }
    }
    .task { await model.refreshAgentCards() }
  }

  private var composerPill: some View {
    HStack(alignment: .bottom, spacing: 8) {
      Button {
        chooseUpload()
      } label: {
        Image(systemName: "plus")
          .font(AgnesTheme.font(size: 15, weight: .medium))
          .foregroundStyle(AgnesTheme.textSecondary)
          .frame(width: 32, height: 32)
          .background(AgnesTheme.hoverWash, in: Circle())
          .contentShape(Circle())
      }
      .buttonStyle(.plain)
      .disabled(
        model.pending.upload != nil || model.currentState.isReadOnly || !model.canIssueCommand
      )
      .help(model.canIssueCommand ? Vocabulary.chatAttachFile : SendBlockedReason.notConnected)
      .accessibilityLabel(Vocabulary.chatAttachFile)
      .padding(.bottom, 6)

      agentSelectorButton
        .padding(.bottom, 6)

      ZStack(alignment: .topLeading) {
        if draft.wrappedValue.isEmpty {
          Text(Vocabulary.chatComposerPlaceholder)
            .font(AgnesTheme.font(size: 14))
            .foregroundStyle(AgnesTheme.textMuted)
            .padding(.horizontal, 5)
            .padding(.vertical, 8)
            .allowsHitTesting(false)
        }
        TextEditor(text: draft)
          .font(AgnesTheme.font(size: 14))
          .foregroundStyle(AgnesTheme.text)
          .scrollContentBackground(.hidden)
          .focused($isEditorFocused)
      }
      .frame(minHeight: 32, maxHeight: 160)
      .padding(.vertical, 6)

      sendOrStopButton
    }
    .padding(.leading, 10)
    .padding(.trailing, 6)
    .padding(.vertical, 6)
    .frame(minHeight: isHero ? AgnesTheme.heroComposerMinHeight : nil)
    .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: radius))
    .overlay {
      RoundedRectangle(cornerRadius: radius)
        .stroke(isEditorFocused ? AgnesTheme.assistant : AgnesTheme.assistantLine, lineWidth: 1.5)
    }
    .background {
      RoundedRectangle(cornerRadius: radius + 4)
        .fill(AgnesTheme.assistant.opacity(isEditorFocused ? 0.14 : 0))
        .padding(-4)
    }
    .animation(.easeOut(duration: 0.12), value: isEditorFocused)
    .onTapGesture { isEditorFocused = true }
  }

  @ViewBuilder
  private var sendOrStopButton: some View {
    if model.turn.isActive {
      Button {
        Task { await model.stop() }
      } label: {
        roundIcon("stop.fill")
      }
      .buttonStyle(.plain)
      .disabled(model.pending.cancel != nil)
      .help(Vocabulary.chatStop)
      .accessibilityLabel(Vocabulary.chatStop)
    } else {
      Button {
        Task { await model.send() }
      } label: {
        roundIcon("arrow.up")
      }
      .buttonStyle(.plain)
      .keyboardShortcut(.return, modifiers: .command)
      .disabled(!model.canSend)
      .opacity(model.canSend ? 1 : 0.45)
      .help(model.sendBlockedReason ?? "\(Vocabulary.chatSend) (\u{2318}\u{21A9})")
      .accessibilityLabel(Vocabulary.chatSend)
    }
  }

  private func roundIcon(_ systemName: String) -> some View {
    Image(systemName: systemName)
      .font(AgnesTheme.font(size: 16, weight: .bold))
      .foregroundStyle(AgnesTheme.actionInk)
      .frame(width: AgnesTheme.sendButtonSize, height: AgnesTheme.sendButtonSize)
      .background(AgnesTheme.assistant, in: Circle())
      .contentShape(Circle())
  }

  private func uploadConfirmationRow(for url: URL) -> some View {
    HStack(spacing: 8) {
      Image(systemName: "tray.and.arrow.up")
      Text(url.lastPathComponent)
        .font(.caption2)
        .lineLimit(1)
      // The spec calls for a user-changeable kind — the panel only infers a
      // starting value (`ChatUploadKind.inferred`).
      Picker(selection: $uploadKind) {
        ForEach(ChatUploadKind.allCases, id: \.self) { kind in
          Text(kind.title).tag(kind)
        }
      } label: {
        EmptyView()
      }
      .pickerStyle(.menu)
      .labelsHidden()
      .frame(width: 110)
      TextField(Vocabulary.chatUploadTableNamePlaceholder, text: $tableName)
        .textFieldStyle(.roundedBorder)
        .frame(width: 170)
      Button(Vocabulary.chatUploadConfirm) {
        let table = tableName.trimmingCharacters(in: .whitespacesAndNewlines)
        Task { await model.upload(url: url, kind: uploadKind, asTable: table.isEmpty ? nil : table) }
        pendingUploadURL = nil
        tableName = ""
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      Button(Vocabulary.commonCancel) {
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
    panel.title = Vocabulary.chatAttachFile
    panel.canChooseDirectories = false
    panel.allowsMultipleSelection = false
    guard panel.runModal() == .OK, let url = panel.url else { return }
    uploadKind = ChatUploadKind.inferred(for: url)
    tableName = ""
    pendingUploadURL = url
  }


  /// The current-agent label now lives on `ChatModel`
  /// (`currentAgentSelectorLabel`) so it is directly testable and shares
  /// the exact same fallback the thread header already used — never the
  /// brand name for a named agent just because `agentCards` has not (yet)
  /// loaded or matched.
  private var currentAgentLabel: String { model.currentAgentSelectorLabel }

  /// A card's own label for the picker list: "Agnes" only for the genuine
  /// default; otherwise its name, slug, or its id as a neutral last resort
  /// — never the brand name for a merely nameless, non-default row.
  private func label(for card: AgentCard) -> String {
    card.ownership.kind == "default"
      ? Vocabulary.brandDefaultName : (card.name ?? card.slug ?? card.id)
  }

  private var filteredAgentCards: [AgentCard] {
    let term = agentFilterTerm.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    guard !term.isEmpty else { return model.agentCards }
    // Match the card's real name/slug too, not only its displayed label —
    // otherwise the default agent's actual `name` never finds it (only
    // its slug did).
    return model.agentCards.filter { card in
      label(for: card).lowercased().contains(term)
        || (card.name ?? "").lowercased().contains(term)
        || (card.slug ?? "").lowercased().contains(term)
    }
  }

  private var agentSelectorButton: some View {
    Button {
      isAgentMenuPresented = true
    } label: {
      Image(systemName: "cpu")
        .font(AgnesTheme.font(size: 14, weight: .medium))
        .foregroundStyle(AgnesTheme.textSecondary)
        .frame(width: 32, height: 32)
        .background(AgnesTheme.hoverWash, in: Circle())
        .contentShape(Circle())
    }
    .buttonStyle(.plain)
    .help(currentAgentLabel)
    .accessibilityLabel(currentAgentLabel)
    .popover(isPresented: $isAgentMenuPresented, arrowEdge: .top) {
      agentMenu
    }
  }

  private var agentMenu: some View {
    VStack(alignment: .leading, spacing: 10) {
      TextField(Vocabulary.librarySearchPlaceholder, text: $agentFilterTerm)
        .textFieldStyle(.roundedBorder)
      if let error = model.agentCardsError {
        Text(error).font(.caption).foregroundStyle(AgnesTheme.warnInk)
      }
      ScrollView {
        VStack(alignment: .leading, spacing: 4) {
          ForEach(filteredAgentCards) { card in
            Button {
              guard card.canChat, let slug = card.slug else { return }
              isAgentMenuPresented = false
              Task { await model.openNew(agentSlug: slug) }
            } label: {
              VStack(alignment: .leading, spacing: 2) {
                Text(label(for: card)).font(AgnesTheme.font(size: 13, weight: .medium))
                if let slug = card.slug {
                  Text(slug).font(.caption2.monospaced()).foregroundStyle(AgnesTheme.textMuted)
                }
              }
              .frame(maxWidth: .infinity, alignment: .leading)
              .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .disabled(!card.canChat)
          }
        }
      }
      .frame(maxHeight: 220)
      Divider().overlay(AgnesTheme.border)
      Button {
        isAgentMenuPresented = false
        app.selectedDestination = .agents
      } label: {
        Text(Vocabulary.chatManageAgents)
      }
      .buttonStyle(.plain)
    }
    .padding(14)
    .frame(width: 280)
  }
}

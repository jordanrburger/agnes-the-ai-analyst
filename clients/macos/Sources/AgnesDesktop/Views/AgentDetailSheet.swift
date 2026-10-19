import AgnesCore
import SwiftUI

struct AgentDetailSheet: View {
  let card: AgentCard
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  let mainSessionID: String?

  @StateObject private var instructions: AgentInstructionsModel
  @Environment(\.dismiss) private var dismiss
  @State private var newText = ""
  @State private var editingID: String?
  @State private var editingText = ""
  @State private var pendingRemoval: StandingInstruction?

  init(
    card: AgentCard, app: AppModel, chat: ChatModel, account: AccountModel, mainSessionID: String?
  ) {
    self.card = card
    self.app = app
    self.chat = chat
    self.account = account
    self.mainSessionID = mainSessionID
    _instructions = StateObject(wrappedValue: AgentInstructionsModel(agentSlug: card.slug ?? card.id))
  }

  private var executable: URL? { app.executableURL }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      header
      Divider().overlay(AgnesTheme.divider)
      ScrollView {
        VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
          if card.slug != nil { instructionsSection }
          webSection
        }
        .padding(20)
      }
    }
    .frame(width: 560, height: 560)
    .background(AgnesTheme.canvas)
    .task(id: executable) {
      guard let executable, card.slug != nil else { return }
      await instructions.load(executable: executable)
    }
    .confirmationDialog(
      Vocabulary.agentsInstructionRemoveConfirm,
      isPresented: Binding(get: { pendingRemoval != nil }, set: { if !$0 { pendingRemoval = nil } }),
      presenting: pendingRemoval
    ) { instruction in
      Button(Vocabulary.libraryAccessRemove, role: .destructive) {
        guard let executable else { return }
        Task { _ = await instructions.remove(instruction, executable: executable) }
      }
    }
  }

  private var header: some View {
    HStack(alignment: .top, spacing: 12) {
      VStack(alignment: .leading, spacing: 4) {
        Text(card.name ?? Vocabulary.agentsUntitled)
          .font(AgnesTheme.font(size: 18, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
        if let role = card.role, !role.isEmpty {
          Text(role)
            .font(AgnesTheme.bodyFont)
            .foregroundStyle(AgnesTheme.textSecondary)
            .fixedSize(horizontal: false, vertical: true)
        }
      }
      Spacer()
      if card.canChat, let slug = card.slug {
        Button(Vocabulary.agentsChat) {
          dismiss()
          Task { await app.openAgentConversation(agentSlug: slug, sessionID: mainSessionID, chat: chat) }
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
      }
      Button(Vocabulary.desktopSheetClose) { dismiss() }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .keyboardShortcut(.cancelAction)
    }
    .padding(20)
  }

  @ViewBuilder
  private var instructionsSection: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Text(Vocabulary.agentsInstructionsHeading).agnesSectionLabel()
        Spacer()
        if instructions.lastChange != nil {
          Button(Vocabulary.agentsInstructionUndo) {
            guard let executable else { return }
            Task { await instructions.undoLastChange(executable: executable) }
          }
          .buttonStyle(.plain)
          .foregroundStyle(AgnesTheme.action)
          .disabled(instructions.isMutating)
        }
      }
      Text(Vocabulary.agentsInstructionsLede)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .fixedSize(horizontal: false, vertical: true)
      switch instructions.availability {
      case .needsUpdate:
        Text(Vocabulary.desktopUpdateCLI)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.text)
          .agnesCard(padding: 14)
      case .unknown:
        ProgressView().controlSize(.small)
      case .available:
        instructionList
      }
      if let error = instructions.errorMessage {
        Text(error)
          .font(.caption)
          .foregroundStyle(AgnesTheme.warnInk)
          .fixedSize(horizontal: false, vertical: true)
      }
    }
  }

  @ViewBuilder
  private var instructionList: some View {
    let list = instructions.list
    let items = list?.items ?? []
    if items.isEmpty, !instructions.isLoading {
      Text(Vocabulary.agentsInstructionsEmpty)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
    }
    ForEach(items) { instruction in
      instructionRow(instruction)
    }
    if let shared = list?.sharedWithYou, !shared.isEmpty {
      Text(Vocabulary.agentsInstructionsShared).agnesSectionLabel().padding(.top, 6)
      ForEach(shared) { instruction in
        Text(instruction.text)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.textSecondary)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(10)
          .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius))
      }
    }
    if list?.isFull != true {
      HStack(alignment: .top, spacing: 8) {
        TextField(Vocabulary.agentsInstructionAddPlaceholder, text: $newText, axis: .vertical)
          .textFieldStyle(.roundedBorder)
          .lineLimit(1...4)
        Button(Vocabulary.agentsInstructionAdd) {
          guard let executable else { return }
          let text = newText
          Task {
            if await instructions.add(text, executable: executable) { newText = "" }
          }
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
        .disabled(
          instructions.isMutating || newText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
      }
    } else {
      Text(Vocabulary.agentsInstructionsFull)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }

  @ViewBuilder
  private func instructionRow(_ instruction: StandingInstruction) -> some View {
    if editingID == instruction.id {
      VStack(alignment: .trailing, spacing: 8) {
        TextField(Vocabulary.agentsInstructionAddPlaceholder, text: $editingText, axis: .vertical)
          .textFieldStyle(.roundedBorder)
          .lineLimit(1...6)
        HStack(spacing: 8) {
          Button(Vocabulary.commonCancel) { editingID = nil }
            .buttonStyle(AgnesSecondaryButtonStyle())
          Button(Vocabulary.commonSave) {
            guard let executable else { return }
            let text = editingText
            Task {
              if await instructions.edit(instruction, text: text, executable: executable) {
                editingID = nil
              }
            }
          }
          .buttonStyle(AgnesPrimaryButtonStyle())
          .disabled(instructions.isMutating)
        }
      }
    } else {
      HStack(alignment: .top, spacing: 8) {
        VStack(alignment: .leading, spacing: 4) {
          Text(instruction.text)
            .font(AgnesTheme.bodyFont)
            .foregroundStyle(AgnesTheme.text)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
          if let updated = instruction.updatedAt {
            TimestampText(iso: updated)
          }
        }
        Spacer(minLength: 8)
        Menu {
          Button(Vocabulary.agentsEdit) {
            editingText = instruction.text
            editingID = instruction.id
          }
          Button(Vocabulary.libraryAccessRemove, role: .destructive) {
            pendingRemoval = instruction
          }
        } label: {
          Image(systemName: "ellipsis")
        }
        .menuStyle(.borderlessButton)
        .fixedSize()
        .disabled(instructions.isMutating)
        .accessibilityLabel(Vocabulary.agentsInstructionActions)
      }
      .padding(12)
      .agnesCard(padding: 0)
    }
  }

  private var webSection: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(Vocabulary.agentsSchedulesHeading).agnesSectionLabel()
      Text(Vocabulary.agentsSchedulesLede)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .fixedSize(horizontal: false, vertical: true)
      Button {
        WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.agents + "?open=" + encodedID)
      } label: {
        HStack(spacing: 4) {
          Text(Vocabulary.agentsOpenSchedules)
          Image(systemName: "arrow.up.forward.square")
        }
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
      .help(Vocabulary.opensInYourBrowser)
    }
  }

  private var encodedID: String {
    var allowed = CharacterSet.alphanumerics
    allowed.insert(charactersIn: "-_.~")
    return card.id.addingPercentEncoding(withAllowedCharacters: allowed) ?? card.id
  }
}

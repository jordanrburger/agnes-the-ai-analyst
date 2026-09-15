import SwiftUI

/// The "View all chats" page (spec 3.5): the web's columns (Title, Agent,
/// Last message, Messages), the archived filter, and per-row actions
/// Pin/Unpin, Rename, Archive/Unarchive, Delete — plus "Delete permanently"
/// only from the archived view.
struct ChatsView: View {
  @ObservedObject var model: ChatsBrowseModel
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel

  @State private var renamingRowID: String?
  @State private var renameText = ""
  @State private var pendingPermanentDelete: ConversationRow?

  private var executable: URL? { app.executableURL }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        header
        content
      }
      .frame(maxWidth: 1220, alignment: .leading)
      .padding(28)
      .frame(maxWidth: .infinity)
    }
    .background(AgnesTheme.canvas)
    .task(id: executable) {
      model.onAuthenticationFailure = { error in account.handle(error) }
      guard let executable else { return }
      await model.refresh(executable: executable)
    }
    .confirmationDialog(
      Vocabulary.chatsDeletePermanently,
      isPresented: Binding(
        get: { pendingPermanentDelete != nil },
        set: { isPresented in
          if !isPresented { pendingPermanentDelete = nil }
        }),
      presenting: pendingPermanentDelete
    ) { row in
      Button(Vocabulary.chatsDeletePermanently, role: .destructive) {
        runAndSyncRail { await model.delete(row, permanent: true, executable: $0) }
      }
    } message: { row in
      Text(Vocabulary.chatsDeletePermanentlyConfirmation(name: row.displayTitle))
    }
  }

  private var header: some View {
    HStack {
      Text(Vocabulary.railChats)
        .font(.system(size: 27, weight: .bold))
        .foregroundStyle(AgnesTheme.text)
      Spacer(minLength: 0)
      Toggle(
        Vocabulary.chatsShowArchived,
        isOn: Binding(
          get: { model.showsArchived },
          set: { value in
            model.showsArchived = value
            guard let executable else { return }
            Task { await model.refresh(executable: executable) }
          })
      )
      .toggleStyle(.switch)
    }
  }

  @ViewBuilder
  private var content: some View {
    if model.needsCLIUpdate {
      updateCLINotice
    } else if model.isLoading, model.rows.isEmpty, model.errorMessage == nil {
      VStack(spacing: 14) {
        ProgressView().controlSize(.large)
      }
      .frame(maxWidth: .infinity, minHeight: 220)
    } else if let error = model.errorMessage {
      errorState(error)
    } else if model.rows.isEmpty {
      ContentUnavailableView(Vocabulary.railNoConversations, systemImage: "bubble.left.and.bubble.right")
        .frame(maxWidth: .infinity, minHeight: 220)
    } else {
      table
    }
  }

  private var updateCLINotice: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(Vocabulary.desktopUpdateCLI)
        .font(.system(size: 14, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
    }
    .agnesCard(padding: 20)
  }

  private func errorState(_ message: String) -> some View {
    VStack(spacing: 12) {
      Text(Vocabulary.railConversationsError)
        .font(.system(size: 14, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(message)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
      Button(Vocabulary.retryButton) {
        guard let executable else { return }
        Task { await model.refresh(executable: executable) }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
    }
    .frame(maxWidth: .infinity, minHeight: 220)
  }

  private var tableColumns: [GridItem] {
    [
      GridItem(.flexible(minimum: 260), alignment: .leading),
      GridItem(.fixed(160), alignment: .leading),
      GridItem(.fixed(160), alignment: .leading),
      GridItem(.fixed(90), alignment: .trailing),
      GridItem(.fixed(28), alignment: .trailing),
    ]
  }

  private var table: some View {
    LazyVGrid(columns: tableColumns, alignment: .leading, spacing: 10) {
      Text(Vocabulary.chatsColumnTitle).font(.caption.weight(.semibold))
        .foregroundStyle(AgnesTheme.textMuted)
      Text(Vocabulary.chatsColumnAgent).font(.caption.weight(.semibold))
        .foregroundStyle(AgnesTheme.textMuted)
      Text(Vocabulary.chatsColumnLastMessage).font(.caption.weight(.semibold))
        .foregroundStyle(AgnesTheme.textMuted)
      Text(Vocabulary.chatsColumnMessages).font(.caption.weight(.semibold))
        .foregroundStyle(AgnesTheme.textMuted)
      Color.clear.frame(height: 1)

      ForEach(model.rows) { row in
        titleCell(row)
        Text(row.agentID ?? "—").font(.system(size: 13)).foregroundStyle(AgnesTheme.textSecondary)
        Text(row.lastMessageAt ?? "—").font(.system(size: 13)).foregroundStyle(AgnesTheme.textSecondary)
        Text(row.messageCount.map(String.init) ?? "—").font(.system(size: 13))
          .foregroundStyle(AgnesTheme.textSecondary)
        rowMenu(row)
      }
    }
  }

  @ViewBuilder
  private func titleCell(_ row: ConversationRow) -> some View {
    if renamingRowID == row.id {
      TextField(Vocabulary.chatsRename, text: $renameText)
        .textFieldStyle(.roundedBorder)
        .onSubmit { commitRename(row) }
        .onExitCommand { renamingRowID = nil }
    } else {
      Button {
        app.selectedDestination = .chat
        Task { await chat.select(conversationID: row.id) }
      } label: {
        HStack(spacing: AgnesTheme.compactSpacing) {
          if row.pinned == true {
            Image(systemName: "pin.fill").foregroundStyle(AgnesTheme.textMuted)
          }
          Text(row.displayTitle)
            .font(.system(size: 13, weight: .medium))
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(1)
        }
      }
      .buttonStyle(.plain)
    }
  }

  @ViewBuilder
  private func rowMenu(_ row: ConversationRow) -> some View {
    Menu {
      Button(row.pinned == true ? Vocabulary.chatsUnpin : Vocabulary.chatsPin) {
        runAndSyncRail { await model.setPinned(row, on: row.pinned != true, executable: $0) }
      }
      Button(Vocabulary.chatsRename) {
        renameText = row.displayTitle
        renamingRowID = row.id
      }
      Button(row.archived == true ? Vocabulary.chatsUnarchive : Vocabulary.chatsArchive) {
        runAndSyncRail { await model.setArchived(row, on: row.archived != true, executable: $0) }
      }
      Button(Vocabulary.chatsDelete, role: .destructive) {
        runAndSyncRail { await model.delete(row, permanent: false, executable: $0) }
      }
      if ChatsBrowseModel.canDeletePermanently(row) {
        Button(Vocabulary.chatsDeletePermanently, role: .destructive) {
          pendingPermanentDelete = row
        }
      }
    } label: {
      Image(systemName: "ellipsis.circle")
    }
    .menuStyle(.borderlessButton)
    .frame(width: 20)
    .disabled(model.isMutating)
  }

  private func commitRename(_ row: ConversationRow) {
    renamingRowID = nil
    let title = renameText
    runAndSyncRail { await model.rename(row, to: title, executable: $0) }
  }

  /// `ChatsBrowseModel.rows` and the rail's `chat.conversations` are two
  /// separate listings over the same server data — every mutation this
  /// screen makes also refreshes the rail's copy, so the two never diverge
  /// until a full re-fetch happens to reconcile them.
  private func runAndSyncRail(_ body: @escaping (URL) async -> Void) {
    guard let executable else { return }
    Task {
      await body(executable)
      await chat.refreshConversations()
    }
  }
}

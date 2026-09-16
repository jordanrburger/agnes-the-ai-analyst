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
    // `onAuthenticationFailure` is assigned once, centrally, by
    // `ContentView` (Fix round 1, Minor 2) — not here too.
    .task(id: executable) {
      guard let executable else { return }
      // The Agent column resolves `agentID` against the roster (fix round
      // 1, Important 3); this screen may be the first one opened this
      // session, so it cannot assume `ChatView` has already populated it.
      await chat.refreshAgents()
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
        .font(AgnesTheme.font(size: 27, weight: .bold, relativeTo: .largeTitle))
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

  /// Fix round 1, Important 1 (re-opens Task 5 Important 4): mirrors
  /// `AgentsView` — an error/needsCLIUpdate full-pane state only applies
  /// while nothing has loaded yet (`model.rows.isEmpty`); once a list is
  /// loaded, any later error (including one from a row mutation) renders as
  /// a banner over the still-visible rows instead of replacing them.
  @ViewBuilder
  private var content: some View {
    if model.needsCLIUpdate, model.rows.isEmpty {
      updateCLINotice
    } else if model.isLoading, model.rows.isEmpty, model.errorMessage == nil {
      VStack(spacing: 14) {
        ProgressView().controlSize(.large)
      }
      .frame(maxWidth: .infinity, minHeight: 220)
    } else if let error = model.errorMessage, model.rows.isEmpty {
      errorState(error)
    } else if model.rows.isEmpty {
      ContentUnavailableView(Vocabulary.railNoConversations, systemImage: "bubble.left.and.bubble.right")
        .frame(maxWidth: .infinity, minHeight: 220)
    } else {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        if let error = model.errorMessage {
          staleDataBanner(error)
        }
        table
        // Deferred wave, B3: real paging — `hasMoreRows` reflects the
        // server's own `next_cursor`, not a `rows.count == pageSize`
        // guess. The disclosure stays up (it is true) until the last page
        // is actually loaded; "Load more" fetches the next one.
        if model.hasMoreRows {
          HStack(spacing: AgnesTheme.compactSpacing) {
            Text(Vocabulary.chatsShowingFirstN(n: model.rows.count))
              .font(.caption)
              .foregroundStyle(AgnesTheme.textMuted)
            if model.isLoadingMore {
              ProgressView().controlSize(.small)
            } else {
              Button(Vocabulary.chatsLoadMore) {
                guard let executable else { return }
                Task { await model.loadMore(executable: executable) }
              }
              .buttonStyle(.link)
              .font(.caption)
            }
          }
        }
      }
    }
  }

  private var updateCLINotice: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(Vocabulary.desktopUpdateCLI)
        .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .body))
        .foregroundStyle(AgnesTheme.text)
    }
    .agnesCard(padding: 20)
  }

  private func errorState(_ message: String) -> some View {
    VStack(spacing: 12) {
      Text(Vocabulary.railConversationsError)
        .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .body))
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

  /// Fix round 1, Important 1: a refresh (or mutation) failure while rows
  /// are already loaded renders as this banner over the stale content,
  /// never as the full-pane `errorState` above — mirrors
  /// `AgentsView.staleDataBanner`.
  private func staleDataBanner(_ message: String) -> some View {
    HStack(alignment: .top, spacing: 10) {
      Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
      VStack(alignment: .leading, spacing: 2) {
        Text(Vocabulary.railConversationsError)
          .font(.caption.weight(.semibold))
          .foregroundStyle(AgnesTheme.text)
        Text(message)
          .font(.caption)
          .foregroundStyle(AgnesTheme.textSecondary)
      }
      Spacer(minLength: 8)
    }
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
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
        Text(ChatsBrowseModel.agentLabel(for: row, agents: chat.agents))
          .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
          .foregroundStyle(AgnesTheme.textSecondary)
        lastMessageCell(row)
        Text(row.messageCount.map(String.init) ?? "—")
          .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
          .foregroundStyle(AgnesTheme.textSecondary)
        rowMenu(row)
      }
    }
  }

  /// Fix round 1, Important 2: relative age (`chats_page.js:667-671`: "on a
  /// conversation list recency is the question"), with the absolute local
  /// time as the hover tooltip, matching the web. A stamp that fails to
  /// parse (or is simply absent) falls back to the raw wire string, or the
  /// same "—" placeholder every other column already uses, rather than a
  /// blank cell.
  private func lastMessageCell(_ row: ConversationRow) -> some View {
    let iso = row.lastMessageAt
    let relative = iso.flatMap { ConversationTimeFormatting.relative(from: $0) } ?? iso ?? "—"
    let absolute = iso.flatMap { ConversationTimeFormatting.absolute(from: $0) }
    return Text(relative)
      .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
      .foregroundStyle(AgnesTheme.textSecondary)
      .help(absolute ?? relative)
  }

  @ViewBuilder
  private func titleCell(_ row: ConversationRow) -> some View {
    if renamingRowID == row.id {
      TextField(Vocabulary.chatsRename, text: $renameText)
        .textFieldStyle(.roundedBorder)
        .disabled(model.isMutating)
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
            .font(AgnesTheme.font(size: 13, weight: .medium, relativeTo: .body))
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
      // Fix round 1, Important 4: no Pin/Unpin at all on an archived row —
      // `chat_row_menu.js:218-221` withholds it in both directions, not
      // just one.
      if ChatsBrowseModel.canPin(row) {
        Button(row.pinned == true ? Vocabulary.chatsUnpin : Vocabulary.chatsPin) {
          runAndSyncRail { await model.setPinned(row, on: row.pinned != true, executable: $0) }
        }
      }
      Button(Vocabulary.chatsRename) {
        renameText = row.displayTitle
        renamingRowID = row.id
      }
      Button(row.archived == true ? Vocabulary.chatsUnarchive : Vocabulary.chatsArchive) {
        runAndSyncRail { await model.setArchived(row, on: row.archived != true, executable: $0) }
      }
      // Minor 1 (fix round 1, deliberately left as-is): the web confirms
      // every delete because on the web Delete is always the hard delete;
      // here it is soft (spec 3.5), and the row can be found again via the
      // Archived filter's "Delete permanently"'s sibling "Restore" — an
      // unconfirmed soft delete is reversible in practice even without an
      // explicit undo toast, so no confirmation dialog was added for it.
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
    .accessibilityLabel(Vocabulary.desktopRowMoreActions)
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

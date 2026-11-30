import AgnesCore
import AppKit
import SwiftUI

struct ArtifactReaderView: View {
  @ObservedObject var reader: ArtifactReaderModel
  @ObservedObject var comments: ReaderCommentsModel
  @ObservedObject var account: AccountModel
  let executable: URL?
  let onDetails: (String, String, Bool?) -> Void

  private struct CommentsKey: Equatable {
    let artifactID: String?
    let pageID: String?
    let version: Int?
    let visible: Bool
  }

  private struct PassageDocument: Equatable {
    let entry: Int?
    let artifactID: String
    let pageID: String?
    let version: Int
    let attempt: Int
    let generation: Int
  }

  private struct MarkKey: Equatable {
    let shown: Bool
    let generation: Int
    let marks: [PassageMark]
  }

  @State private var finishedAttempt: Int?
  @State private var capturing = false

  private var commentsKey: CommentsKey {
    let ready = reader.phase == .document || reader.phase == .spaceIndex
    return CommentsKey(
      artifactID: ready ? reader.info?.id : nil, pageID: ready ? reader.current?.pageID : nil,
      version: ready ? reader.shownVersion : nil, visible: reader.showsComments && ready)
  }

  private var documentShown: Bool {
    reader.phase == .document && reader.documentURL != nil && finishedAttempt == reader.attempt
  }

  private var passageDocument: PassageDocument? {
    guard documentShown, let artifactID = reader.info?.id, let version = reader.shownVersion else { return nil }
    return PassageDocument(
      entry: reader.current?.id, artifactID: artifactID, pageID: reader.current?.pageID, version: version,
      attempt: reader.attempt, generation: reader.passages.generation)
  }

  private var commentsMatchDocument: Bool {
    guard let target = comments.target else { return false }
    return target.artifactID == reader.info?.id && target.pageID == reader.current?.pageID
      && target.version == reader.shownVersion
  }

  private var mayCommentOnSelection: Bool {
    guard passageDocument != nil else { return false }
    return !(commentsMatchDocument && comments.listing?.mayComment == false)
  }

  private var markKey: MarkKey {
    var marks: [PassageMark] = []
    if documentShown, commentsMatchDocument, let listing = comments.listing {
      marks = listing.threads.compactMap { thread in
        thread.anchor.map { PassageMark(id: thread.id, anchor: $0, open: (thread.status ?? .open) == .open) }
      }
      .sorted { $0.open && !$1.open }
    }
    return MarkKey(shown: documentShown, generation: reader.passages.generation, marks: marks)
  }

  var body: some View {
    VStack(spacing: 0) {
      toolbar
      Divider().overlay(AgnesTheme.divider)
      if reader.hasNewerVersion { newerBanner }
      HStack(spacing: 0) {
        content
          .frame(maxWidth: .infinity, maxHeight: .infinity)
        if reader.showsComments {
          Divider().overlay(AgnesTheme.divider)
          ReaderCommentsInspector(
            comments: comments, account: account, onLink: { reader.openLink($0) },
            onClose: { reader.showsComments = false },
            onShowInText: documentShown && commentsMatchDocument ? { showInText($0) } : nil)
            .frame(width: 360)
        }
      }
    }
    .background(AgnesTheme.canvas)
    .task(id: commentsKey) {
      let key = commentsKey
      guard key.visible, let id = key.artifactID else {
        comments.detach()
        return
      }
      await comments.show(artifactID: id, pageID: key.pageID, version: key.version)
    }
    .onChange(of: comments.loadRevision) { _, _ in
      Task { await revealLinkedComment(entry: reader.current?.id) }
    }
    .task(id: markKey) {
      let key = markKey
      guard key.shown else { return }
      await reader.passages.mark(key.marks)
    }
    .onAppear {
      let passages = reader.passages
      comments.onPassagePosted = { [weak passages] anchor in
        guard let passages else { return }
        Task { await passages.deselect(anchor) }
      }
    }
    .task(id: reader.current?.id) {
      while !Task.isCancelled {
        do {
          try await Task.sleep(nanoseconds: ArtifactReaderModel.headCheckSeconds * 1_000_000_000)
        } catch {
          return
        }
        await reader.checkHead()
      }
    }
  }

  private func revealLinkedComment(entry: Int?) async {
    guard let entry, reader.current?.id == entry, let link = reader.current?.comment,
      comments.phase == .loaded
    else { return }
    guard let found = await comments.reveal(link, knownPages: reader.pages.map(\.id)),
      !Task.isCancelled, reader.current?.id == entry
    else { return }
    if case .onPage(let pageID) = found {
      reader.moveCommentToPage(pageID)
    } else {
      reader.commentRevealed()
    }
  }

  private func commentOnSelection() {
    guard !capturing, mayCommentOnSelection, let bound = passageDocument else { return }
    capturing = true
    Task { @MainActor in
      let captured = await reader.passages.capture()
      capturing = false
      guard passageDocument == bound else { return }
      switch captured {
      case .passage(let selection):
        comments.startPassage(
          selection.anchor, artifactID: bound.artifactID, pageID: bound.pageID, version: bound.version)
      case .text(let quote):
        comments.quoteInDraft(quote, artifactID: bound.artifactID, pageID: bound.pageID, version: bound.version)
      case nil:
        comments.cannotReadSelection(artifactID: bound.artifactID, pageID: bound.pageID, version: bound.version)
      }
      reader.showsComments = true
    }
  }

  private func openThread(_ id: String) {
    guard reader.showsComments, commentsMatchDocument else { return }
    comments.focus(threadID: id)
  }

  private func showInText(_ thread: RemoteCommentThread) {
    guard let bound = passageDocument else { return }
    let id = thread.id
    Task { @MainActor in
      let shown = await reader.passages.reveal(id, anchor: thread.anchor)
      guard passageDocument == bound, commentsMatchDocument else { return }
      guard !shown else {
        comments.notePlace(nil, threadID: id)
        return
      }
      let note: String
      switch reader.passages.places[id] {
      case .ambiguous: note = Vocabulary.commentsSeveralInText
      case .missing: note = thread.stale ? Vocabulary.commentsStaleNotInText : Vocabulary.commentsNotInText
      case .found, nil: note = Vocabulary.commentsNotVisible
      }
      comments.notePlace(note, threadID: id)
    }
  }

  private var toolbar: some View {
    HStack(spacing: 10) {
      Button(action: reader.goBack) { Image(systemName: "chevron.left") }
        .keyboardShortcut("[", modifiers: .command)
        .help(Vocabulary.readerBack)
        .accessibilityLabel(Vocabulary.readerBack)
      Button(action: reader.goForward) { Image(systemName: "chevron.right") }
        .keyboardShortcut("]", modifiers: .command)
        .disabled(!reader.canGoForward)
        .help(Vocabulary.readerForward)
        .accessibilityLabel(Vocabulary.readerForward)
      Text(reader.title)
        .font(AgnesTheme.font(size: 15, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
        .lineLimit(1)
        .truncationMode(.middle)
      if !reader.pages.isEmpty { pagesMenu }
      if let version = reader.shownVersion, reader.phase == .document {
        Text(Vocabulary.readerVersion(number: version))
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
      Spacer(minLength: 0)
      if reader.phase == .loading { ProgressView().controlSize(.small) }
      Button(action: reader.reload) { Image(systemName: "arrow.clockwise") }
        .keyboardShortcut("r", modifiers: .command)
        .help(Vocabulary.artifactsReloadText)
        .accessibilityLabel(Vocabulary.artifactsReloadText)
      if reader.passages.hasSelection, mayCommentOnSelection {
        Button(action: commentOnSelection) {
          Label(Vocabulary.commentsOnSelection, systemImage: "plus.bubble")
            .labelStyle(.titleAndIcon)
        }
        .disabled(capturing)
        .help(Vocabulary.commentsOnSelection)
      }
      Toggle(isOn: $reader.showsComments) {
        HStack(spacing: 4) {
          Image(systemName: "text.bubble")
          if comments.openCount > 0, comments.target?.artifactID == reader.info?.id {
            Text(String(comments.openCount))
          }
        }
      }
      .toggleStyle(.button)
      .disabled(reader.info == nil)
      .help(Vocabulary.artifactsTabComments)
      .accessibilityLabel(Vocabulary.artifactsTabComments)
      shareMenu
    }
    .buttonStyle(.borderless)
    .padding(.horizontal, 16)
    .padding(.vertical, 10)
  }

  private var pagesMenu: some View {
    Menu {
      Button {
        reader.showPage(nil)
      } label: {
        if reader.current?.pageID == nil {
          Label(Vocabulary.readerHomePage, systemImage: "checkmark")
        } else {
          Text(Vocabulary.readerHomePage)
        }
      }
      Divider()
      ForEach(reader.pages) { page in
        Button {
          reader.showPage(page.id)
        } label: {
          if reader.current?.pageID == page.id {
            Label(page.title ?? Vocabulary.artifactsUntitled, systemImage: "checkmark")
          } else {
            Text(page.title ?? Vocabulary.artifactsUntitled)
          }
        }
      }
    } label: {
      Label(Vocabulary.readerPages, systemImage: "doc.on.doc")
    }
    .fixedSize()
  }

  private var shareMenu: some View {
    Menu {
      Button(Vocabulary.readerCopyLink) {
        guard let link = reader.readerLink else { return }
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(link.absoluteString, forType: .string)
      }
      .disabled(reader.readerLink == nil)
      Button(Vocabulary.readerOpenInBrowser) { openInBrowser() }
        .disabled(reader.readerLink == nil && reader.info == nil)
      Divider()
      Button(Vocabulary.readerDetails) {
        guard let info = reader.info else { return }
        onDetails(info.id, info.title ?? Vocabulary.artifactsUntitled, info.raw["i_watch"]?.boolValue)
      }
      .disabled(reader.info == nil)
    } label: {
      Image(systemName: "square.and.arrow.up")
    }
    .menuIndicator(.hidden)
    .fixedSize()
    .help(Vocabulary.readerShare)
    .accessibilityLabel(Vocabulary.readerShare)
  }

  private var newerBanner: some View {
    HStack(spacing: 10) {
      Image(systemName: "sparkles")
      Text(Vocabulary.readerNewerVersion)
      Button(Vocabulary.artifactsReloadText, action: reader.reload)
        .buttonStyle(.link)
      Spacer(minLength: 0)
    }
    .font(AgnesTheme.metaFont)
    .foregroundStyle(AgnesTheme.infoInk)
    .padding(.horizontal, 16)
    .padding(.vertical, 6)
    .background(AgnesTheme.infoBackground)
  }

  @ViewBuilder
  private var content: some View {
    switch reader.phase {
    case .idle, .loading:
      VStack(spacing: 10) {
        ProgressView()
        Text(Vocabulary.readerOpening)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    case .document:
      if let url = reader.documentURL, let policy = reader.policy {
        ReaderWebView(
          url: url, policy: policy, attempt: reader.attempt,
          onLoad: { reader.webWillLoad(attempt: $0) },
          onNavigate: { reader.handle($0) },
          onAnswer: { attempt, status in reader.webAnswered(attempt: attempt, status: status) },
          onFail: { reader.webFailed(attempt: $0) },
          onFinish: { finishedAttempt = $0 },
          passages: reader.passages,
          offersComment: { copies in (copies || reader.passages.hasSelection) && mayCommentOnSelection },
          onCommentSelection: commentOnSelection,
          onPassage: openThread)
      }
    case .spaceIndex:
      SpaceIndexView(reader: reader, account: account)
    case .failed(let failure):
      failureView(failure)
    }
  }

  private func failureView(_ failure: ReaderFailure) -> some View {
    VStack(spacing: 12) {
      Text(failureMessage(failure))
        .font(AgnesTheme.font(size: 15, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
        .multilineTextAlignment(.center)
        .frame(maxWidth: 480)
      HStack(spacing: AgnesTheme.compactSpacing) {
        if failure == .signIn {
          Button(Vocabulary.readerSignInAgain) {
            guard let profile = account.activeProfile, let executable else { return }
            Task {
              await account.signInAgain(profile: profile, executable: executable)
              reader.reload()
            }
          }
          .buttonStyle(AgnesPrimaryButtonStyle())
        } else if failure.retries {
          Button(Vocabulary.retryButton, action: reader.reload)
            .buttonStyle(AgnesPrimaryButtonStyle())
        }
        if reader.readerLink != nil || reader.info != nil {
          Button(Vocabulary.readerOpenInBrowser) { openInBrowser() }
            .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
  }

  private func failureMessage(_ failure: ReaderFailure) -> String {
    guard failure == .signIn else { return failure.message }
    return Vocabulary.readerSignIn(host: account.activeServerHost ?? "")
  }

  private func openInBrowser() {
    if let link = reader.readerLink {
      WebLinkOpener.openArtifact(link.absoluteString, readerURL: link.absoluteString, webUrl: account.webUrl)
    } else if let id = reader.info?.id {
      WebLinkOpener.open(webUrl: account.webUrl, path: "/artifacts/" + AgnesRESTClient.segment(id))
    }
  }
}

struct SpaceIndexView: View {
  @ObservedObject var reader: ArtifactReaderModel
  @ObservedObject var account: AccountModel

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        if reader.spaceGroups.allSatisfy(\.items.isEmpty) {
          ArtifactsNotice(title: Vocabulary.spaceIndexEmpty, lede: nil) { EmptyView() }
        }
        ForEach(reader.spaceGroups) { group in
          VStack(alignment: .leading, spacing: 10) {
            if let label = group.label {
              Text(label).agnesSectionLabel()
            }
            LazyVGrid(columns: [GridItem(.adaptive(minimum: 240, maximum: 360), spacing: 14)], spacing: 14) {
              ForEach(group.items) { item in
                SpaceItemCard(item: item, client: reader.client(), onRESTError: account.handleREST) {
                  open(item)
                }
              }
            }
          }
        }
        if reader.spaceNextOffset != nil {
          HStack(spacing: AgnesTheme.compactSpacing) {
            Button(Vocabulary.artifactsLoadMore) { Task { await reader.loadMoreSpace() } }
              .buttonStyle(AgnesSecondaryButtonStyle())
              .disabled(reader.spaceLoadingMore)
            if reader.spaceLoadingMore { ProgressView().controlSize(.small) }
          }
          .frame(maxWidth: .infinity)
        }
      }
      .frame(maxWidth: 1320, alignment: .leading)
      .padding(28)
      .frame(maxWidth: .infinity)
    }
  }

  private func open(_ item: RemoteSpaceItem) {
    if item.locked {
      guard let raw = item.requestAccessURL else { return }
      if raw.hasPrefix("/") {
        WebLinkOpener.open(webUrl: account.webUrl, path: raw)
      } else if let url = URL(string: raw), reader.client()?.isOnServer(raw) == true {
        WebLinkOpener.openExternal(url)
      }
      return
    }
    reader.open(artifactID: item.id, title: item.title)
  }
}

struct SpaceItemCard: View {
  let item: RemoteSpaceItem
  let client: AgnesRESTClient?
  let onRESTError: (Error, String) -> Void
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      VStack(alignment: .leading, spacing: 0) {
        CoverImageView(path: item.coverPath, client: client, onRESTError: onRESTError)
          .frame(height: 130)
          .frame(maxWidth: .infinity)
        VStack(alignment: .leading, spacing: 5) {
          Text(item.title ?? Vocabulary.artifactsUntitled)
            .font(AgnesTheme.font(size: 14, weight: .semibold))
            .foregroundStyle(item.locked ? AgnesTheme.textMuted : AgnesTheme.text)
            .lineLimit(2)
            .multilineTextAlignment(.leading)
          if item.locked {
            Label(Vocabulary.spaceLocked, systemImage: "lock")
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.textMuted)
            if item.requestAccessURL != nil {
              Text(Vocabulary.spaceRequestAccess)
                .font(AgnesTheme.metaFont)
                .foregroundStyle(AgnesTheme.action)
            }
          } else if let summary = item.summary {
            Text(summary)
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.textSecondary)
              .lineLimit(3)
              .multilineTextAlignment(.leading)
          }
          if let updated = item.updatedAt { TimestampText(iso: updated) }
        }
        .padding(12)
      }
      .frame(maxWidth: .infinity, alignment: .topLeading)
      .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .clipShape(RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .overlay {
        RoundedRectangle(cornerRadius: AgnesTheme.cardRadius).stroke(AgnesTheme.border, lineWidth: 1)
      }
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

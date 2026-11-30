import AgnesCore
import SwiftUI

struct ReaderCommentsInspector: View {
  @ObservedObject var comments: ReaderCommentsModel
  @ObservedObject var account: AccountModel
  let onLink: (URL) -> Bool
  let onClose: () -> Void
  var onShowInText: ((RemoteCommentThread) -> Void)?

  private static let hiddenPickerLabel = ""

  private var mayComment: Bool { comments.listing?.mayComment ?? false }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      header
      Divider().overlay(AgnesTheme.divider)
      ScrollViewReader { proxy in
        ScrollView {
          VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
            content
          }
          .padding(16)
          .frame(maxWidth: .infinity, alignment: .leading)
        }
        .onChange(of: comments.revealRevision) { _, _ in
          guard let id = comments.revealedThreadID else { return }
          withAnimation { proxy.scrollTo(id, anchor: .top) }
        }
      }
      Divider().overlay(AgnesTheme.divider)
      composer
    }
    .background(AgnesTheme.surface)
    .environment(\.openURL, OpenURLAction { url in
      onLink(url) || WebLinkOpener.openExternal(url) ? .handled : .discarded
    })
  }

  private var header: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack {
        Text(Vocabulary.artifactsTabComments)
          .font(AgnesTheme.font(size: 14, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
        Spacer(minLength: 0)
        Button(action: onClose) { Image(systemName: "sidebar.right") }
          .buttonStyle(.borderless)
          .help(Vocabulary.commentsClose)
          .accessibilityLabel(Vocabulary.commentsClose)
      }
      Picker(Self.hiddenPickerLabel, selection: $comments.status) {
        ForEach(RemoteCommentStatus.allCases, id: \.self) { status in
          Text(statusTitle(status)).tag(status)
        }
      }
      .pickerStyle(.segmented)
      .labelsHidden()
      .accessibilityLabel(Vocabulary.artifactsStatusLabel)
    }
    .padding(16)
  }

  private func statusTitle(_ status: RemoteCommentStatus) -> String {
    let title: String
    switch status {
    case .open: title = Vocabulary.commentsStatusOpen
    case .addressed: title = Vocabulary.artifactsCommentAddressed
    case .dismissed: title = Vocabulary.artifactsCommentDismissed
    }
    let count = comments.count(status)
    return count > 0 ? title + " " + String(count) : title
  }

  @ViewBuilder
  private var content: some View {
    switch comments.phase {
    case .idle, .loading:
      ProgressView().frame(maxWidth: .infinity, minHeight: 120)
    case .failed(let failure):
      VStack(alignment: .leading, spacing: 8) {
        Text(failure == .noAccess ? Vocabulary.artifactsCommentsClosed : Vocabulary.commentsLoadFailed)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
        Button(Vocabulary.retryButton) { Task { await comments.reload() } }
          .buttonStyle(AgnesSecondaryButtonStyle())
      }
    case .loaded:
      if comments.listing?.seesEveryone == false {
        Text(Vocabulary.commentsOwnOnly)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
      if let notice = comments.notice {
        Text(notice)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
      if let error = comments.actionError {
        Text(error)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
      }
      let sections = comments.sections
      if sections.isEmpty {
        Text(
          comments.listing?.threads.isEmpty ?? true
            ? Vocabulary.artifactsCommentsEmpty : Vocabulary.commentsNoneWithStatus
        )
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textMuted)
      }
      if !sections.passages.isEmpty {
        section(Vocabulary.commentsOnPassages, sections.passages)
      }
      if !sections.document.isEmpty {
        section(Vocabulary.commentsOnDocument, sections.document)
      }
    }
  }

  private func section(_ title: String, _ threads: [RemoteCommentThread]) -> some View {
    VStack(alignment: .leading, spacing: 12) {
      Text(title).agnesSectionLabel()
      ForEach(threads) { thread in
        threadView(thread)
      }
    }
  }

  private func threadView(_ thread: RemoteCommentThread) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      if let quote = thread.quote, !quote.isEmpty {
        HStack(alignment: .top, spacing: 8) {
          Rectangle().fill(AgnesTheme.assistantLine).frame(width: 3)
          VStack(alignment: .leading, spacing: 2) {
            Text(quote)
              .font(AgnesTheme.font(size: 12).italic())
              .foregroundStyle(AgnesTheme.textSecondary)
              .lineLimit(4)
            if thread.stale {
              Text(Vocabulary.commentsStale)
                .font(AgnesTheme.font(size: 11))
                .foregroundStyle(AgnesTheme.textMuted)
            }
            if let onShowInText {
              Button(Vocabulary.commentsShowInText) { onShowInText(thread) }
                .buttonStyle(.link)
                .font(AgnesTheme.metaFont)
            }
            if let note = comments.placeNotes[thread.id] {
              Text(note)
                .font(AgnesTheme.font(size: 11))
                .foregroundStyle(AgnesTheme.textMuted)
            }
          }
        }
        .fixedSize(horizontal: false, vertical: true)
      }
      byline(thread.authorName, thread.createdAt)
      AgentMarkdownView(markdown: thread.body)
      ForEach(thread.replies) { reply in
        VStack(alignment: .leading, spacing: 4) {
          byline(reply.authorName, reply.createdAt)
          AgentMarkdownView(markdown: reply.body)
        }
        .padding(.leading, 12)
      }
      threadActions(thread)
    }
    .padding(12)
    .background(AgnesTheme.canvas, in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius))
    .overlay {
      let revealed = comments.revealedThreadID == thread.id
      RoundedRectangle(cornerRadius: AgnesTheme.rowRadius)
        .stroke(revealed ? AgnesTheme.action : AgnesTheme.border, lineWidth: revealed ? 2 : 1)
    }
    .id(thread.id)
  }

  private func byline(_ author: String?, _ created: String?) -> some View {
    HStack(spacing: 6) {
      Text(author ?? Vocabulary.artifactsCommentAuthorFallback)
        .font(AgnesTheme.font(size: 12, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      if let created { TimestampText(iso: created) }
    }
  }

  @ViewBuilder
  private func threadActions(_ thread: RemoteCommentThread) -> some View {
    let actions = comments.actions(for: thread)
    let replying = mayComment && (thread.status ?? .open) == .open
    if replying || !actions.isEmpty {
      VStack(alignment: .leading, spacing: 6) {
        if replying {
          HStack(spacing: 6) {
            TextField(
              Vocabulary.commentsReplyPlaceholder,
              text: Binding(
                get: { comments.replyDrafts[thread.id] ?? "" },
                set: { comments.replyDrafts[thread.id] = $0 }),
              axis: .vertical
            )
            .textFieldStyle(.roundedBorder)
            .lineLimit(1...4)
            Button(Vocabulary.artifactsPostReply) { Task { await comments.postReply(to: thread.id) } }
              .buttonStyle(AgnesSecondaryButtonStyle())
              .disabled(
                comments.postingReplyTo != nil
                  || (comments.replyDrafts[thread.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
          }
        }
        if !actions.isEmpty {
          HStack(spacing: 10) {
            ForEach(actions) { action in
              Button(actionTitle(action)) { Task { await comments.perform(action, on: thread) } }
                .buttonStyle(.link)
                .font(AgnesTheme.metaFont)
                .disabled(comments.changingThread != nil)
            }
            if comments.changingThread == thread.id { ProgressView().controlSize(.mini) }
          }
        }
      }
    }
  }

  private func actionTitle(_ action: RemoteCommentAction) -> String {
    switch action {
    case .markAddressed: Vocabulary.commentsMarkAddressed
    case .dismiss: Vocabulary.commentsDismiss
    case .reopen: Vocabulary.commentsReopen
    case .withdraw: Vocabulary.commentsWithdraw
    }
  }

  private func passageQuote(_ passage: ReaderPassageComment) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      Text(Vocabulary.commentsSelectedPassage).agnesSectionLabel()
      HStack(alignment: .top, spacing: 8) {
        Rectangle().fill(AgnesTheme.assistantLine).frame(width: 3)
        Text(passage.anchor.exact)
          .font(AgnesTheme.font(size: 12).italic())
          .foregroundStyle(AgnesTheme.textSecondary)
          .lineLimit(4)
          .textSelection(.enabled)
      }
      .fixedSize(horizontal: false, vertical: true)
      if let version = passage.target.version, version != comments.target?.version {
        Text(Vocabulary.commentsFromVersion(version: version))
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
      Button(Vocabulary.commentsWholeDocumentInstead) { comments.dropPassage() }
        .buttonStyle(.link)
        .font(AgnesTheme.metaFont)
        .disabled(comments.isPosting)
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }

  @ViewBuilder
  private var composer: some View {
    if comments.phase == .loaded {
      if mayComment {
        let passage = comments.shownPassage
        VStack(alignment: .trailing, spacing: 8) {
          if let passage { passageQuote(passage) }
          TextField(
            passage == nil ? Vocabulary.artifactsCommentPlaceholder : Vocabulary.commentsPassagePlaceholder,
            text: $comments.draft, axis: .vertical
          )
          .textFieldStyle(.roundedBorder)
          .lineLimit(2...6)
          .accessibilityLabel(passage == nil ? Vocabulary.artifactsCommentPlaceholder : Vocabulary.commentsSelectedPassage)
          HStack {
            if comments.isPosting { ProgressView().controlSize(.small) }
            Button(Vocabulary.artifactsPostComment) { Task { await comments.postComment() } }
              .buttonStyle(AgnesPrimaryButtonStyle())
              .keyboardShortcut(.return, modifiers: .command)
              .disabled(
                comments.isPosting || comments.target?.version == nil
                  || comments.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
          }
        }
        .padding(16)
      } else {
        Text(Vocabulary.artifactsCommentsClosed)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
          .padding(16)
      }
    }
  }
}

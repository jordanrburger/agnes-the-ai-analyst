import AgnesCore
import SwiftUI

struct ArtifactDetailSheet: View {
  enum Tab: Hashable, CaseIterable, Identifiable {
    case overview
    case comments
    case text

    var id: Self { self }

    var title: String {
      switch self {
      case .overview: Vocabulary.artifactsTabOverview
      case .comments: Vocabulary.artifactsTabComments
      case .text: Vocabulary.artifactsTabText
      }
    }
  }

  @ObservedObject var model: ArtifactsModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  @Environment(\.dismiss) private var dismiss
  @State private var tab: Tab = .overview
  @State private var newComment = ""
  @State private var replyDrafts: [String: String] = [:]

  private static let hiddenPickerLabel = ""

  private var executable: URL? { app.executableURL }
  private var row: ArtifactRow? { model.presentedRow }

  private var readerURL: URL? {
    WebLinkOpener.artifactURL(
      model.linkReaderURL, readerURL: model.linkReaderURL, webUrl: account.webUrl)
  }

  private var guardedLinks: OpenURLAction {
    let trusted = model.linkReaderURL
    let webUrl = account.webUrl
    return OpenURLAction { url in
      WebLinkOpener.openArtifact(url.absoluteString, readerURL: trusted, webUrl: webUrl)
        ? .handled : .discarded
    }
  }

  private func sectionError(_ title: String, _ message: String, retry: @escaping () async -> Void)
    -> some View
  {
    VStack(alignment: .leading, spacing: 6) {
      Text(title)
        .font(AgnesTheme.font(size: 13, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(message)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.warnInk)
      Button(Vocabulary.retryButton) {
        Task { await retry() }
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      header
        .padding(.horizontal, 24)
        .padding(.top, 22)
        .padding(.bottom, 14)
      Picker(Self.hiddenPickerLabel, selection: $tab) {
        ForEach(Tab.allCases) { tab in
          Text(tab.title).tag(tab)
        }
      }
      .pickerStyle(.segmented)
      .labelsHidden()
      .frame(maxWidth: 420)
      .padding(.horizontal, 24)
      .padding(.bottom, 12)
      Divider().overlay(AgnesTheme.divider)
      ScrollView {
        VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
          switch tab {
          case .overview: overview
          case .comments: commentsTab
          case .text: textTab
          }
        }
        .frame(maxWidth: AgnesTheme.readingColumnWidth, alignment: .leading)
        .padding(24)
        .frame(maxWidth: .infinity, alignment: .leading)
      }
      .environment(\.openURL, guardedLinks)
    }
    .background(AgnesTheme.canvas)
    .onChange(of: tab) { _, next in
      guard next == .text, model.text == nil, let executable else { return }
      Task { await model.loadText(executable: executable) }
    }
  }

  private var header: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack(alignment: .top, spacing: 12) {
        Text(model.detail?.title ?? row?.title ?? "")
          .font(AgnesTheme.font(size: 20, weight: .bold))
          .foregroundStyle(AgnesTheme.text)
          .textSelection(.enabled)
          .fixedSize(horizontal: false, vertical: true)
        Spacer(minLength: 0)
        Button {
          dismiss()
        } label: {
          Image(systemName: "xmark.circle.fill")
            .foregroundStyle(AgnesTheme.textMuted)
        }
        .buttonStyle(.plain)
        .accessibilityLabel(Vocabulary.desktopSheetClose)
      }
      HStack(spacing: 10) {
        ArtifactStatusPill(status: model.detail?.status ?? row?.status ?? "draft")
        if let owner = row?.ownerName {
          Text(owner)
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.textSecondary)
        }
        if let access = row?.access {
          ArtifactAccessLabel(access: access)
        }
        Spacer(minLength: 0)
        watchButton
        Button {
          guard let readerURL else { return }
          WebLinkOpener.openArtifact(
            readerURL.absoluteString, readerURL: model.linkReaderURL, webUrl: account.webUrl)
        } label: {
          HStack(spacing: 4) {
            Text(Vocabulary.inboxOpen)
            Image(systemName: "arrow.up.forward.square")
          }
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
        .disabled(readerURL == nil)
        .help(Vocabulary.opensInYourBrowser)
      }
      if model.watchNeedsChannel {
        HStack(spacing: 8) {
          Text(Vocabulary.artifactsWatchNeedsChannel)
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.infoInk)
          Button {
            WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.artifactWatches)
          } label: {
            HStack(spacing: 4) {
              Text(Vocabulary.menuMyWatches)
              Image(systemName: "arrow.up.forward.square")
            }
          }
          .buttonStyle(.plain)
          .foregroundStyle(AgnesTheme.action)
          .help(Vocabulary.opensInYourBrowser)
        }
        .padding(10)
        .background(AgnesTheme.infoBackground, in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius))
      }
      if let error = model.watchError {
        Text(error)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
      }
    }
  }

  private var watchButton: some View {
    let watched = row?.isWatched ?? false
    return Button {
      guard let executable else { return }
      Task { await model.toggleWatch(executable: executable) }
    } label: {
      HStack(spacing: 4) {
        Image(systemName: watched ? "eye.slash" : "eye")
        Text(watched ? Vocabulary.artifactsStopWatching : Vocabulary.artifactsWatch)
      }
    }
    .buttonStyle(AgnesSecondaryButtonStyle())
    .disabled(model.isChangingWatch || model.isCheckingWatch || row == nil)
    .help(Vocabulary.artifactsWatchHelp)
  }

  @ViewBuilder
  private var overview: some View {
    VStack(alignment: .leading, spacing: 10) {
      fact(Vocabulary.libraryColumnOwner, row?.ownerName)
      fact(Vocabulary.libraryColumnSharing, row?.access?.title)
      if let updated = row?.updatedAt {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
          factLabel(Vocabulary.artifactsUpdated)
          TimestampText(iso: updated)
        }
      }
    }
    if let summary = row?.summary {
      Text(summary)
        .font(AgnesTheme.font(size: 14))
        .foregroundStyle(AgnesTheme.text)
        .textSelection(.enabled)
        .fixedSize(horizontal: false, vertical: true)
    }
    if let row {
      ArtifactChips(values: row.tags + row.topics)
    }
    if let error = model.detailError {
      sectionError(Vocabulary.artifactsDetailLoadFailed, error) {
        guard let executable else { return }
        await model.reloadDetail(executable: executable)
      }
    } else if model.detail == nil {
      ProgressView().frame(maxWidth: .infinity, minHeight: 60)
    }
    Text(Vocabulary.artifactsVersions)
      .agnesSectionLabel()
      .padding(.top, 8)
    if let error = model.versionsError {
      sectionError(Vocabulary.artifactsVersionsLoadFailed, error) {
        guard let executable else { return }
        await model.reloadVersions(executable: executable)
      }
    } else if !model.versionsLoaded {
      ProgressView().frame(maxWidth: .infinity, minHeight: 60)
    } else if model.versions.isEmpty {
      Text(Vocabulary.artifactsNoVersions)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textMuted)
    } else {
      VStack(alignment: .leading, spacing: 0) {
        ForEach(model.versions) { version in
          versionRow(version)
          if version.id != model.versions.last?.id {
            Divider().overlay(AgnesTheme.divider)
          }
        }
      }
      .agnesCard(padding: 0)
    }
  }

  private func versionRow(_ version: ArtifactVersionRow) -> some View {
    HStack(alignment: .firstTextBaseline, spacing: 10) {
      Text(Vocabulary.artifactsVersionNumber(number: version.number))
        .font(AgnesTheme.font(size: 13, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      if version.number == model.detail?.headVersion {
        Text(Vocabulary.artifactsVersionCurrent)
          .font(AgnesTheme.font(size: 11, weight: .semibold))
          .foregroundStyle(AgnesTheme.selectedInk)
          .padding(.horizontal, 6)
          .padding(.vertical, 1)
          .background(AgnesTheme.actionTint, in: Capsule())
      }
      if let note = version.note {
        Text(note)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.textSecondary)
          .lineLimit(2)
      }
      Spacer(minLength: 0)
      if let created = version.createdAt {
        TimestampText(iso: created)
      }
    }
    .padding(.horizontal, 14)
    .padding(.vertical, 10)
  }

  @ViewBuilder
  private func fact(_ label: String, _ value: String?) -> some View {
    if let value {
      HStack(alignment: .firstTextBaseline, spacing: 12) {
        factLabel(label)
        Text(value)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.text)
      }
    }
  }

  private func factLabel(_ label: String) -> some View {
    Text(label)
      .font(AgnesTheme.metaFont)
      .foregroundStyle(AgnesTheme.textMuted)
      .frame(width: 90, alignment: .leading)
  }

  private var canComment: Bool { model.canComment }

  @ViewBuilder
  private var commentsTab: some View {
    if model.detail?.commentsOpen == false, !canComment {
      Text(Vocabulary.artifactsCommentsClosed)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textMuted)
    }
    if canComment {
      VStack(alignment: .trailing, spacing: 8) {
        TextField(Vocabulary.artifactsCommentPlaceholder, text: $newComment, axis: .vertical)
          .textFieldStyle(.roundedBorder)
          .lineLimit(2...8)
        Button(Vocabulary.artifactsPostComment) {
          guard let executable else { return }
          let body = newComment
          Task {
            if await model.postComment(body, thread: nil, executable: executable) {
              newComment = ""
            }
          }
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
        .disabled(
          model.isPostingComment || newComment.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
      }
    }
    if let error = model.commentError {
      Text(error)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.warnInk)
    }
    if model.commentsReloadFailed {
      HStack(spacing: 8) {
        Text(Vocabulary.artifactsCommentsReloadFailed)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
        Button(Vocabulary.artifactsCommentsReload) {
          guard let executable else { return }
          Task { await model.reloadComments(executable: executable) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(model.isReloadingComments)
      }
    }
    let threads = model.comments?.threads ?? []
    if let error = model.commentsError, model.comments == nil {
      sectionError(Vocabulary.artifactsCommentsLoadFailed, error) {
        guard let executable else { return }
        await model.reloadComments(executable: executable)
      }
    } else if model.comments == nil {
      ProgressView().frame(maxWidth: .infinity, minHeight: 60)
    } else if threads.isEmpty {
      Text(Vocabulary.artifactsCommentsEmpty)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textMuted)
    } else {
      ForEach(threads) { thread in
        threadCard(thread)
      }
    }
  }

  private func threadCard(_ thread: ArtifactCommentThread) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      commentHeader(author: thread.authorName, createdAt: thread.createdAt) {
        if let number = thread.versionNumber {
          Text(Vocabulary.artifactsVersionNumber(number: number))
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.textMuted)
        }
        commentStatus(thread.status)
      }
      if let quote = thread.quote {
        HStack(alignment: .top, spacing: 8) {
          RoundedRectangle(cornerRadius: 1.5)
            .fill(AgnesTheme.assistantLine)
            .frame(width: 3)
          Text(quote)
            .font(AgnesTheme.bodyFont)
            .italic()
            .foregroundStyle(AgnesTheme.textSecondary)
            .lineLimit(4)
        }
      }
      if let title = thread.title {
        Text(title)
          .font(AgnesTheme.font(size: 14, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
      }
      AgentMarkdownView(markdown: thread.body)
      ForEach(thread.replies) { reply in
        VStack(alignment: .leading, spacing: 4) {
          commentHeader(author: reply.authorName, createdAt: reply.createdAt) { EmptyView() }
          AgentMarkdownView(markdown: reply.body)
        }
        .padding(.leading, 16)
      }
      if canComment {
        HStack(spacing: 8) {
          TextField(
            Vocabulary.artifactsPostReply,
            text: Binding(
              get: { replyDrafts[thread.id] ?? "" },
              set: { replyDrafts[thread.id] = $0 }),
            axis: .vertical
          )
          .textFieldStyle(.roundedBorder)
          .lineLimit(1...6)
          Button(Vocabulary.artifactsPostReply) {
            guard let executable else { return }
            let body = replyDrafts[thread.id] ?? ""
            Task {
              if await model.postComment(body, thread: thread.id, executable: executable) {
                replyDrafts[thread.id] = nil
              }
            }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .disabled(
            model.isPostingComment
              || (replyDrafts[thread.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                .isEmpty)
        }
        .padding(.leading, 16)
      }
    }
    .agnesCard(padding: 14)
  }

  private func commentHeader<Trailing: View>(
    author: String?, createdAt: String?, @ViewBuilder trailing: () -> Trailing
  ) -> some View {
    HStack(spacing: 8) {
      Text(author ?? Vocabulary.artifactsCommentAuthorFallback)
        .font(AgnesTheme.font(size: 13, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      if let createdAt {
        TimestampText(iso: createdAt)
      }
      Spacer(minLength: 0)
      trailing()
    }
  }

  @ViewBuilder
  private func commentStatus(_ status: String) -> some View {
    switch status {
    case "addressed":
      Text(Vocabulary.artifactsCommentAddressed)
        .font(AgnesTheme.font(size: 11, weight: .semibold))
        .foregroundStyle(AgnesTheme.successInk)
        .padding(.horizontal, 6)
        .padding(.vertical, 1)
        .background(AgnesTheme.successBackground, in: Capsule())
    case "dismissed":
      Text(Vocabulary.artifactsCommentDismissed)
        .font(AgnesTheme.font(size: 11, weight: .semibold))
        .foregroundStyle(AgnesTheme.textSecondary)
        .padding(.horizontal, 6)
        .padding(.vertical, 1)
        .background(AgnesTheme.surfaceSunken, in: Capsule())
    default:
      EmptyView()
    }
  }

  @ViewBuilder
  private var textTab: some View {
    Text(Vocabulary.artifactsTextNotice)
      .font(AgnesTheme.metaFont)
      .foregroundStyle(AgnesTheme.infoInk)
      .padding(10)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(AgnesTheme.infoBackground, in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius))
    if model.isTextStale, !model.isLoadingText {
      HStack(spacing: 8) {
        Text(Vocabulary.artifactsTextNewerVersion)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
        Button(Vocabulary.artifactsReloadText) {
          guard let executable else { return }
          Task { await model.reloadNewerVersion(executable: executable) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
      }
    }
    if model.isLoadingText {
      ProgressView().frame(maxWidth: .infinity, minHeight: 120)
    } else if let error = model.textError {
      Text(error)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.warnInk)
      Button(Vocabulary.retryButton) {
        guard let executable else { return }
        Task { await model.loadText(executable: executable) }
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
    } else if let text = model.text {
      if text.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
        Text(Vocabulary.artifactsTextEmpty)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.textMuted)
      } else {
        AgentMarkdownView(blocks: model.textBlocks)
      }
      if text.truncated {
        Text(Vocabulary.artifactsTextTruncated)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
    }
  }
}

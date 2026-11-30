import AgnesCore
import AppKit
import SwiftUI

struct ChannelView: View {
  @ObservedObject var model: ChannelModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  @Environment(\.controlActiveState) private var controlActiveState
  @State private var newTopicTitle = ""
  @State private var confirmsMarkDone = false
  @State private var isPinnedToBottom = true
  @State private var mentionSelection = 0
  @State private var dismissedMentionDraft: String?
  @State private var composerSelection: NSRange?
  @FocusState private var isComposerFocused: Bool

  private static let bottomAnchor = "channel-bottom"
  private static let topicsColumnWidth: CGFloat = 240
  private static let groupingGap: TimeInterval = 5 * 60

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      header
      if let banner = statusBanner {
        Text(banner)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(.horizontal, 24)
          .padding(.vertical, 8)
          .background(AgnesTheme.warnBackground)
      }
      Divider().overlay(AgnesTheme.border)
      if let locked = model.lockedReason {
        centered(locked)
      } else {
        HStack(spacing: 0) {
          topicsColumn
            .frame(width: Self.topicsColumnWidth)
            .background(AgnesTheme.surface)
          Divider().overlay(AgnesTheme.border)
          threadPane
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
      }
    }
    .accessibilityElement(children: .contain)
    .accessibilityLabel(Vocabulary.channelsViewLabel)
    .environment(\.openURL, guardedLinks)
    .onAppear {
      model.setAppActive(controlActiveState != .inactive)
      model.setVisible(true)
      model.setWindowKey(controlActiveState == .key)
    }
    .onDisappear {
      model.setWindowKey(false)
      model.setVisible(false)
    }
    .onChange(of: controlActiveState) { _, state in
      model.setAppActive(state != .inactive)
      model.setWindowKey(state == .key)
    }
    .confirmationDialog(
      Vocabulary.channelsMarkDoneTitle, isPresented: $confirmsMarkDone, titleVisibility: .visible
    ) {
      Button(Vocabulary.channelsMarkDone) {
        Task { await model.setSelectedThreadDone(true) }
      }
      Button(Vocabulary.commonCancel, role: .cancel) {}
    } message: {
      Text(Vocabulary.channelsMarkDoneMessage)
    }
  }

  private var guardedLinks: OpenURLAction {
    let webUrl = account.webUrl
    let router = app.artifactLinkRouter
    return OpenURLAction { url in
      if router?(url) == true { return .handled }
      return WebLinkOpener.openArtifact(url.absoluteString, readerURL: nil, webUrl: webUrl)
        ? .handled : .discarded
    }
  }

  private var statusBanner: String? {
    switch model.channel?.status {
    case "sealed": Vocabulary.channelsStatusSealed
    case "blocked": Vocabulary.channelsStatusBlocked
    case "agent_unavailable":
      ChannelText.knownReason(model.channel?.askAgentRefusal) ?? Vocabulary.channelsReasonAgentUnavailable
    case "archived": Vocabulary.channelsReasonArchived
    default: nil
    }
  }

  private var header: some View {
    HStack(alignment: .center, spacing: 12) {
      VStack(alignment: .leading, spacing: 2) {
        if let channel = model.channel {
          Text(Vocabulary.channelsWithAgent(agent: channel.displayAgentName))
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.textMuted)
          Text(channel.name)
            .font(AgnesTheme.pageTitleFont)
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(1)
          ChannelMembersControl(model: model, webUrl: account.webUrl)
            .padding(.top, 4)
        }
      }
      Spacer(minLength: 0)
      if let channelID = model.channel?.id {
        Button {
          let encoded =
            channelID.addingPercentEncoding(withAllowedCharacters: .urlPathAllowed) ?? channelID
          WebLinkOpener.open(
            webUrl: account.webUrl, path: Vocabulary.Path.channels + "/" + encoded + "/settings")
        } label: {
          HStack(spacing: 4) {
            Text(Vocabulary.desktopMenuSettings)
            Image(systemName: "arrow.up.right").font(AgnesTheme.font(size: 10, weight: .semibold))
          }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .help(Vocabulary.opensInYourBrowser)
      }
    }
    .padding(.horizontal, 24)
    .padding(.vertical, 16)
  }

  private func centered(_ text: String) -> some View {
    Text(text)
      .font(AgnesTheme.bodyFont)
      .foregroundStyle(AgnesTheme.textMuted)
      .multilineTextAlignment(.center)
      .frame(maxWidth: 420)
      .frame(maxWidth: .infinity, maxHeight: .infinity)
  }

  private var topicsColumn: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 2) {
        Text(Vocabulary.channelsTeamTopics)
          .agnesSectionLabel()
          .padding(.horizontal, AgnesTheme.compactSpacing)
          .padding(.top, AgnesTheme.spacing)
          .padding(.bottom, 6)
        if model.channel?.isArchived != true {
          newTopicField
        }
        if let error = model.topicError {
          errorText(error).padding(.horizontal, AgnesTheme.compactSpacing)
        }
        ForEach(model.openThreads) { thread in
          threadRow(thread)
        }
        doneToggle
        if model.showsDoneThreads {
          if let done = model.doneThreads, !done.isEmpty {
            ForEach(done) { thread in
              threadRow(thread)
            }
          } else if model.doneThreads != nil {
            Text(Vocabulary.channelsNoDoneTopics)
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.textMuted)
              .padding(.horizontal, AgnesTheme.compactSpacing)
          }
        }
      }
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .padding(.bottom, AgnesTheme.spacing)
    }
  }

  private var newTopicField: some View {
    HStack(spacing: 6) {
      TextField(Vocabulary.channelsNewTopicPlaceholder, text: $newTopicTitle)
        .textFieldStyle(.roundedBorder)
        .onSubmit(startTopic)
      Button(Vocabulary.channelsStart, action: startTopic)
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(newTopicTitle.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
    }
    .padding(.horizontal, AgnesTheme.compactSpacing)
    .padding(.bottom, 8)
  }

  private func startTopic() {
    let title = newTopicTitle
    Task {
      if await model.createTopic(title: title) { newTopicTitle = "" }
    }
  }

  private var doneToggle: some View {
    Button {
      Task { await model.toggleDoneThreads() }
    } label: {
      HStack(spacing: 6) {
        Image(systemName: model.showsDoneThreads ? "chevron.down" : "chevron.right")
          .font(AgnesTheme.font(size: 9, weight: .semibold))
        Text(Vocabulary.channelsDoneTopics)
      }
      .font(AgnesTheme.metaFont)
      .foregroundStyle(AgnesTheme.textMuted)
      .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .padding(.top, 8)
    .accessibilityAddTraits(model.showsDoneThreads ? [.isButton, .isSelected] : .isButton)
  }

  private func threadRow(_ thread: ChannelThread) -> some View {
    let selected = model.threadID == thread.id
    let unread = !selected && thread.unread > 0
    return Button {
      Task { await model.selectThread(thread.id) }
    } label: {
      HStack(spacing: 6) {
        Text(thread.title)
          .font(selected || unread ? AgnesTheme.railRowSelectedFont : AgnesTheme.railRowFont)
          .foregroundStyle(
            selected ? AgnesTheme.selectedInk : thread.isClosed ? AgnesTheme.textSecondary : AgnesTheme.text
          )
          .lineLimit(2)
        Spacer(minLength: 0)
        if thread.isAgentAnswering {
          ProgressView().controlSize(.mini)
        }
        if unread { UnreadDot() }
      }
      .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight, alignment: .leading)
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .agnesRowHighlight(isSelected: selected)
    .accessibilityLabel(
      unread ? [thread.title, Vocabulary.railChannelUnread].joined(separator: ", ") : thread.title)
    .accessibilityAddTraits(selected ? [.isButton, .isSelected] : .isButton)
  }

  @ViewBuilder
  private var threadPane: some View {
    if let thread = model.selectedThread {
      VStack(alignment: .leading, spacing: 0) {
        threadHeader(thread)
        Divider().overlay(AgnesTheme.divider)
        transcript
        footer
      }
    } else if model.isLoading {
      ProgressView().frame(maxWidth: .infinity, maxHeight: .infinity)
    } else if let error = model.listingError {
      VStack(spacing: 12) {
        Text(error)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.textMuted)
          .multilineTextAlignment(.center)
        Button(Vocabulary.desktopRetry) {
          Task { await model.retryListing() }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
      }
      .frame(maxWidth: 420)
      .frame(maxWidth: .infinity, maxHeight: .infinity)
    } else if model.hasLoadedThreads, model.openThreads.isEmpty {
      centered(Vocabulary.channelsNoTopics)
    } else if let error = model.actionError {
      centered(error)
    } else {
      Color.clear
    }
  }

  private func threadHeader(_ thread: ChannelThread) -> some View {
    HStack(spacing: 12) {
      Text(thread.title)
        .font(AgnesTheme.font(size: 15, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
        .lineLimit(2)
      Spacer(minLength: 0)
      if model.threadClosed {
        Button(Vocabulary.railReopenTopic) {
          Task { await model.setSelectedThreadDone(false) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(model.channel?.isArchived == true)
      } else {
        Button(Vocabulary.channelsMarkDone) { confirmsMarkDone = true }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .disabled(model.channel?.isArchived == true)
      }
    }
    .padding(.horizontal, 24)
    .padding(.vertical, 12)
  }

  private var transcript: some View {
    let newestSeq = model.messages.last?.seq ?? 0
    return ScrollViewReader { proxy in
      ScrollView {
        LazyVStack(alignment: .leading, spacing: 0) {
          if let error = model.threadLoadError, model.messages.isEmpty {
            VStack(spacing: 10) {
              Text(error)
                .font(AgnesTheme.bodyFont)
                .foregroundStyle(AgnesTheme.textMuted)
                .multilineTextAlignment(.center)
              Button(Vocabulary.desktopRetry) {
                Task { await model.retryThread() }
              }
              .buttonStyle(AgnesSecondaryButtonStyle())
            }
            .frame(maxWidth: .infinity)
            .padding(.vertical, 24)
          }
          if model.hasEarlierMessages {
            Button(Vocabulary.chatLoadEarlier) {
              Task { await model.loadEarlier() }
            }
            .buttonStyle(AgnesSecondaryButtonStyle())
            .disabled(model.isLoadingEarlier)
            .frame(maxWidth: .infinity)
            .padding(.vertical, 12)
          }
          ForEach(Array(model.messages.enumerated()), id: \.element.seq) { index, message in
            messageRow(message, showsHeader: showsHeader(at: index))
          }
          if let outcome = model.visibleOutcome {
            noteRow(ChannelText.outcome(outcome))
          }
          if let working = model.workingText {
            workingRow(working)
          }
          Color.clear
            .frame(height: 1)
            .id(Self.bottomAnchor)
            .onAppear {
              isPinnedToBottom = true
              model.reportNewestVisible(seq: newestSeq)
            }
            .onDisappear { isPinnedToBottom = false }
        }
        .frame(maxWidth: AgnesTheme.readingColumnWidth, alignment: .leading)
        .padding(.horizontal, 24)
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
      }
      .onChange(of: newestSeq) { _, seq in
        guard isPinnedToBottom else { return }
        Task { @MainActor in
          proxy.scrollTo(Self.bottomAnchor, anchor: .bottom)
          model.reportNewestVisible(seq: seq)
        }
      }
      .onChange(of: model.threadID) { _, _ in
        isPinnedToBottom = true
      }
      .onChange(of: model.isLoading) { _, loading in
        guard !loading else { return }
        Task { @MainActor in proxy.scrollTo(Self.bottomAnchor, anchor: .bottom) }
      }
    }
  }

  private func showsHeader(at index: Int) -> Bool {
    guard index > 0 else { return true }
    let message = model.messages[index]
    let previous = model.messages[index - 1]
    guard message.authorKind != .system else { return false }
    if previous.authorKind != message.authorKind || previous.authorUserID != message.authorUserID {
      return true
    }
    guard let now = message.createdAt.flatMap(ConversationTimeFormatting.parse),
      let before = previous.createdAt.flatMap(ConversationTimeFormatting.parse)
    else { return false }
    return now.timeIntervalSince(before) > Self.groupingGap
  }

  @ViewBuilder
  private func messageRow(_ message: ChannelMessage, showsHeader: Bool) -> some View {
    if message.authorKind == .system {
      noteRow(ChannelText.systemNote(message.body))
    } else {
      VStack(alignment: .leading, spacing: 4) {
        if showsHeader {
          HStack(alignment: .firstTextBaseline, spacing: 8) {
            if message.authorKind == .agent {
              Image(systemName: "cpu")
                .font(AgnesTheme.font(size: 11))
                .foregroundStyle(AgnesTheme.assistant)
                .accessibilityHidden(true)
            }
            Text(model.authorLabel(message))
              .font(AgnesTheme.font(size: 13, weight: .semibold))
              .foregroundStyle(message.authorKind == .agent ? AgnesTheme.assistant : AgnesTheme.text)
            if let created = message.createdAt {
              TimestampText(iso: created)
            }
          }
          .padding(.top, 10)
        }
        if message.authorKind == .agent {
          AgentMarkdownView(blocks: model.answerBlocks[message.seq] ?? [.paragraph(message.body)])
        } else {
          Text(message.body)
            .font(AgnesTheme.font(size: 14))
            .foregroundStyle(AgnesTheme.text)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
        }
      }
      .padding(.vertical, 2)
      .frame(maxWidth: .infinity, alignment: .leading)
    }
  }

  private func noteRow(_ text: String) -> some View {
    HStack(spacing: 6) {
      Image(systemName: "info.circle")
        .foregroundStyle(AgnesTheme.textMuted)
        .accessibilityHidden(true)
      Text(text)
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
    }
    .font(AgnesTheme.metaFont)
    .padding(.horizontal, 10)
    .padding(.vertical, 6)
    .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius))
    .padding(.vertical, 6)
  }

  private func workingRow(_ text: String) -> some View {
    HStack(alignment: .center, spacing: 10) {
      AgentActivityIndicator()
      Text(text)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
      Spacer(minLength: 0)
      if model.canStopRunningTurn {
        Button(Vocabulary.chatStop) {
          Task { await model.stopRunningTurn() }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(model.isStopping)
      }
    }
    .padding(10)
    .background(AgnesTheme.assistantSoft, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
    .padding(.vertical, 8)
  }

  private var footer: some View {
    VStack(alignment: .leading, spacing: 6) {
      if model.showsRefreshNotice {
        Text(Vocabulary.channelsRefreshFailed)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
      }
      if let error = model.actionError {
        errorText(error)
      }
      if model.showsPossibleDuplicate {
        HStack(spacing: 10) {
          Text(Vocabulary.channelsPossibleDuplicate)
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.warnInk)
            .fixedSize(horizontal: false, vertical: true)
          Spacer(minLength: 0)
          Button(Vocabulary.channelsDiscardDraft) { model.discardDraft() }
            .buttonStyle(AgnesSecondaryButtonStyle())
        }
      }
      if model.isReadOnly {
        Text(
          model.channel?.isArchived == true
            ? Vocabulary.channelsArchivedPlaceholder : Vocabulary.channelsTopicDonePlaceholder
        )
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(12)
        .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      } else {
        composer
      }
    }
    .frame(maxWidth: AgnesTheme.readingColumnWidth, alignment: .leading)
    .padding(.horizontal, 24)
    .padding(.vertical, 12)
    .frame(maxWidth: .infinity, alignment: .leading)
  }


  private var composer: some View {
    VStack(alignment: .leading, spacing: 4) {
      TextField(Vocabulary.channelsWriteMessage, text: $model.draft, axis: .vertical)
        .textFieldStyle(.plain)
        .font(AgnesTheme.font(size: 14))
        .foregroundStyle(AgnesTheme.text)
        .lineLimit(2...8)
        .focused($isComposerFocused)
        .onKeyPress(keys: [.return, .tab, .upArrow, .downArrow, .escape], phases: .down) { press in
          handleComposerKey(press)
        }
        .onChange(of: model.draft) { _, _ in
          mentionSelection = 0
          syncComposerSelection()
        }
        .onChange(of: isComposerFocused) { _, _ in
          syncComposerSelection()
        }
        .onReceive(NotificationCenter.default.publisher(for: NSTextView.didChangeSelectionNotification)) {
          note in
          guard isComposerFocused, let editor = note.object as? NSTextView,
            editor === ComposerReturnKey.activeEditor
          else { return }
          composerSelection = editor.selectedRange()
        }
        .padding(.horizontal, 5)
        .padding(.top, 4)
        .accessibilityLabel(Vocabulary.channelsWriteMessage)
      HStack(alignment: .center, spacing: 10) {
        if model.channel?.agentSlug?.isEmpty == false {
          Toggle(isOn: $model.askAgent) {
            Text(Vocabulary.channelsAskToggle(agent: model.agentName))
              .font(AgnesTheme.metaFont)
              .lineLimit(1)
          }
          .toggleStyle(.checkbox)
          .disabled(model.askBlockedReason != nil)
          .fixedSize()
        }
        Text(model.composerHint)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
          .lineLimit(1)
          .truncationMode(.tail)
          .help(model.composerHint)
        Spacer(minLength: 0)
        Button {
          Task { await model.send() }
        } label: {
          Group {
            if model.isSending {
              ProgressView().controlSize(.small)
            } else {
              Image(systemName: "arrow.up")
                .font(AgnesTheme.font(size: 14, weight: .bold))
                .foregroundStyle(AgnesTheme.actionInk)
            }
          }
          .frame(width: 32, height: 32)
          .background(AgnesTheme.assistant.opacity(model.canSend ? 1 : 0.45), in: Circle())
          .contentShape(Circle())
        }
        .buttonStyle(.plain)
        .keyboardShortcut(.return, modifiers: .command)
        .disabled(!model.canSend)
        .help(Vocabulary.desktopChatSend)
        .accessibilityLabel(Vocabulary.desktopChatSend)
      }
    }
    .padding(.leading, 12)
    .padding(.trailing, 6)
    .padding(.vertical, 8)
    .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.composerRadius))
    .overlay {
      RoundedRectangle(cornerRadius: AgnesTheme.composerRadius)
        .stroke(isComposerFocused ? AgnesTheme.assistant : AgnesTheme.assistantLine, lineWidth: 1.5)
    }
    .background {
      RoundedRectangle(cornerRadius: AgnesTheme.composerRadius + 4)
        .fill(AgnesTheme.assistant.opacity(isComposerFocused ? 0.14 : 0))
        .padding(-4)
    }
    .animation(.easeOut(duration: 0.12), value: isComposerFocused)
    .overlay(alignment: .topLeading) {
      if let items = mentionItems {
        mentionMenu(items)
          .offset(y: -(Self.mentionMenuHeight(rows: items.count) + 6))
      }
    }
  }

  private var mentionItems: [ChannelMentionOption]? {
    mentionItems(selection: composerSelection)
  }

  private func mentionItems(selection: NSRange?) -> [ChannelMentionOption]? {
    guard !model.isReadOnly, isComposerFocused, dismissedMentionDraft != model.draft,
      let selection
    else { return nil }
    return ChannelMention.menuItems(model.mentionOptions, text: model.draft, selection: selection)
      .map { Array($0.prefix(Self.mentionLimit)) }
  }

  private func syncComposerSelection() {
    composerSelection = isComposerFocused ? ComposerReturnKey.activeEditor?.selectedRange() : nil
  }

  private static let mentionLimit = 8
  private static let mentionRowSpacing: CGFloat = 2
  private static let mentionMenuPadding: CGFloat = 4

  private static func mentionMenuHeight(rows: Int) -> CGFloat {
    let count = CGFloat(max(rows, 1))
    return count * AgnesTheme.railRowHeight + (count - 1) * mentionRowSpacing + 2 * mentionMenuPadding
  }

  private func selectedMentionIndex(_ items: [ChannelMentionOption]) -> Int? {
    if items.indices.contains(mentionSelection), !items[mentionSelection].isDisabled {
      return mentionSelection
    }
    return items.firstIndex { !$0.isDisabled }
  }

  private func handleComposerKey(_ press: KeyPress) -> KeyPress.Result {
    syncComposerSelection()
    if let items = mentionItems(selection: composerSelection), !ComposerReturnKey.isComposing {
      switch press.key {
      case .escape:
        dismissedMentionDraft = model.draft
        return .handled
      case .upArrow, .downArrow:
        stepMention(items, by: press.key == .downArrow ? 1 : -1)
        return .handled
      case .return, .tab:
        if press.modifiers.isDisjoint(with: [.command, .control, .shift, .option]),
          let index = selectedMentionIndex(items)
        {
          pickMention(items[index])
          return .handled
        }
      default:
        break
      }
    }
    guard press.key == .return else { return .ignored }
    return ComposerReturnKey.handle(press) {
      Task { await model.send() }
    }
  }

  private func stepMention(_ items: [ChannelMentionOption], by direction: Int) {
    guard items.contains(where: { !$0.isDisabled }) else { return }
    var index = selectedMentionIndex(items) ?? 0
    repeat {
      index = (index + direction + items.count) % items.count
    } while items[index].isDisabled
    mentionSelection = index
  }

  private func pickMention(_ option: ChannelMentionOption) {
    guard !option.isDisabled, let selection = composerSelection,
      let insertion = ChannelMention.inserting(option, into: model.draft, selection: selection)
    else { return }
    model.draft = insertion.text
    composerSelection = insertion.selection
    isComposerFocused = true
    Task { @MainActor in
      await Task.yield()
      guard let editor = ComposerReturnKey.activeEditor,
        (editor.string as NSString).length >= insertion.selection.location
      else { return }
      editor.setSelectedRange(insertion.selection)
      composerSelection = insertion.selection
    }
  }

  private func mentionMenu(_ items: [ChannelMentionOption]) -> some View {
    let selected = selectedMentionIndex(items)
    return VStack(alignment: .leading, spacing: Self.mentionRowSpacing) {
      if items.isEmpty {
        Text(Vocabulary.channelsMentionNobody)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
          .padding(.horizontal, 8)
          .frame(height: AgnesTheme.railRowHeight)
      } else {
        ForEach(Array(items.enumerated()), id: \.element.id) { index, option in
          mentionRow(option, isSelected: index == selected)
            .onHover { hovering in
              if hovering, !option.isDisabled { mentionSelection = index }
            }
            .onTapGesture { pickMention(option) }
        }
      }
    }
    .padding(Self.mentionMenuPadding)
    .frame(width: 340, alignment: .leading)
    .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
    .overlay {
      RoundedRectangle(cornerRadius: AgnesTheme.cardRadius).stroke(AgnesTheme.border, lineWidth: 1)
    }
    .shadow(color: .black.opacity(0.12), radius: 12, y: 4)
  }

  private func mentionRow(_ option: ChannelMentionOption, isSelected: Bool) -> some View {
    HStack(spacing: 8) {
      ChannelAvatar(name: option.name, isAgent: option.kind == .agent)
      Text(option.name)
        .font(AgnesTheme.font(size: 13, weight: .medium))
        .foregroundStyle(AgnesTheme.text)
        .lineLimit(1)
      Text(option.token)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .lineLimit(1)
        .truncationMode(.middle)
      Spacer(minLength: 8)
      Text(option.kind == .agent ? Vocabulary.channelsKindAgent : Vocabulary.channelsKindPerson)
        .font(AgnesTheme.font(size: 11))
        .foregroundStyle(AgnesTheme.textMuted)
    }
    .padding(.horizontal, 8)
    .frame(height: AgnesTheme.railRowHeight)
    .background(
      isSelected ? AgnesTheme.actionTint : Color.clear,
      in: RoundedRectangle(cornerRadius: AgnesTheme.rowRadius)
    )
    .opacity(option.isDisabled ? 0.5 : 1)
    .contentShape(Rectangle())
    .help(option.isDisabled ? (model.askBlockedReason ?? "") : option.token)
    .accessibilityElement(children: .combine)
    .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
  }

  private func errorText(_ text: String) -> some View {
    Text(text)
      .font(AgnesTheme.metaFont)
      .foregroundStyle(AgnesTheme.dangerInk)
      .fixedSize(horizontal: false, vertical: true)
  }
}

import AgnesCore
import SwiftUI
import UIKit

enum CommentRoute: Hashable {
  case thread(String)
  case compose
  case passage(PassageSelection)
}

struct ArtifactCommentsSheet: View {
  let panel: CommentsPanel

  var body: some View {
    CommentsContent(panel: panel, container: .sheet)
      .presentationDetents([.medium, .large])
      .presentationDragIndicator(.visible)
      .onAppear { panel.sheetAppeared() }
      .onDisappear { panel.sheetDismissed() }
  }
}

struct CommentsContent: View {
  let panel: CommentsPanel
  let container: CommentsContainer
  var edges: Edge.Set = []

  @Environment(\.scenePhase) private var scenePhase
  @State private var settled = false
  @AccessibilityFocusState private var titleFocused: Bool

  var body: some View {
    @Bindable var panel = panel
    VStack(spacing: 0) {
      if container == .column { header }
      NavigationStack(path: Binding(get: { panel.path }, set: { panel.setPath($0, from: container) })) {
        Group {
          if let model = panel.model {
            CommentListView(
              model: model, panel: panel, container: container, status: $panel.status
            )
            .id(model.id)
          } else {
            ProgressView()
              .frame(maxWidth: .infinity, maxHeight: .infinity)
              .background(Paper.canvas)
          }
        }
        .ignoresSafeArea(.container, edges: edges)
        .modifier(bar)
        .navigationDestination(for: CommentRoute.self) { route in
          if let model = panel.model {
            destination(route, model)
              .id(route)
              .ignoresSafeArea(.container, edges: edges)
              .modifier(bar)
          }
        }
      }
    }
    .tint(Paper.action)
    .environment(
      \.openURL,
      OpenURLAction { url in
        if CommentMarkdown.mayOpen(url) { panel.link = url }
        return .handled
      }
    )
    .alert(
      panel.link.map { PhoneText.openDestination(ArtifactReading.destination($0)) } ?? "",
      isPresented: Binding(
        get: { settled && panel.container == container && panel.link != nil },
        set: { if !$0, panel.container == container { panel.link = nil } }),
      presenting: panel.link
    ) { url in
      Button(PhoneText.cancel, role: .cancel) {}
      Button(PhoneText.open) { panel.request = .link(url) }
    }
    .onChange(of: scenePhase) { _, phase in
      if phase != .active { panel.model?.flushDrafts() }
    }
    .onDisappear { panel.model?.flushDrafts() }
    .task {
      guard container == .column else { return }
      try? await Task.sleep(for: .milliseconds(300))
      titleFocused = true
    }
    .task {
      try? await Task.sleep(for: CommentsPanel.settle)
      settled = true
    }
  }

  private var bar: CommentsBar {
    CommentsBar(hidden: container == .column) { panel.request = .done }
  }

  private var header: some View {
    HStack(spacing: 8) {
      if !panel.path.isEmpty {
        Button {
          panel.setPath(Array(panel.path.dropLast()), from: container)
        } label: {
          Image(systemName: "chevron.backward")
            .font(.body.weight(.semibold))
            .frame(width: 44, height: 44)
            .contentShape(Rectangle())
        }
        .accessibilityLabel(CommentText.back)
      }
      Text(title)
        .font(.headline)
        .foregroundStyle(Paper.text)
        .lineLimit(2)
        .accessibilityAddTraits(.isHeader)
        .accessibilityFocused($titleFocused)
      Spacer(minLength: 8)
      if panel.path.isEmpty {
        Button(CommentText.done) { panel.request = .done }
          .frame(minWidth: 44, minHeight: 44)
      }
    }
    .padding(.leading, panel.path.isEmpty ? 20 : 8)
    .padding(.trailing, 20)
    .padding(.vertical, 12)
    .background(Paper.canvas.ignoresSafeArea())
  }

  private var title: String {
    switch panel.path.last {
    case nil, .thread: CommentText.title
    case .compose: CommentText.commentOnDocument
    case .passage: CommentText.commentOnPassage
    }
  }

  @ViewBuilder
  private func destination(_ route: CommentRoute, _ model: ArtifactCommentsModel) -> some View {
    switch route {
    case .thread(let id):
      CommentThreadView(model: model, panel: panel, container: container, threadID: id)
    case .passage(let selection):
      PassageComposeView(model: model, panel: panel, selection: selection) { panel.setPath([.compose], from: container) }
    case .compose:
      CommentComposeView(model: model)
    }
  }

}

private struct CommentsBar: ViewModifier {
  let hidden: Bool
  let onDone: () -> Void

  func body(content: Content) -> some View {
    content
      .toolbar(hidden ? .hidden : .automatic, for: .navigationBar)
      .toolbar {
        if !hidden {
          ToolbarItem(placement: .topBarTrailing) { Button(CommentText.done, action: onDone) }
        }
      }
  }
}

private struct CommentListView: View {
  let model: ArtifactCommentsModel
  let panel: CommentsPanel
  let container: CommentsContainer
  @Binding var status: CommentStatus
  @State private var unsent: [PassageAnchor] = []
  @State private var discarding: WaitingComment?

  private func title(of status: CommentStatus) -> String {
    let open = model.listing?.openCount ?? 0
    return status == .open && open > 0 ? "\(status.title) (\(open))" : status.title
  }

  var body: some View {
    List {
      if !model.waiting.isEmpty {
        Section {
          ForEach(model.waiting) { comment in
            Button {
              panel.request = .waiting(comment)
            } label: {
              WaitingCommentRow(comment: comment, here: model.isHere(comment), offline: model.savesForLater)
            }
            .buttonStyle(.plain)
            .swipeActions(edge: .trailing, allowsFullSwipe: false) {
              if comment.state != .sending { discardButton(comment) }
            }
            .contextMenu { if comment.state != .sending { discardButton(comment) } }
          }
        } header: {
          Text(CommentText.waitingTitle)
        } footer: {
          VStack(alignment: .leading, spacing: 4) {
            if model.discardFailed { Text(CommentText.discardFailed).foregroundStyle(Paper.dangerInk) }
            if model.waiting.contains(where: { $0.state == .notSent }) {
              Text(model.savesForLater ? CommentText.waitingOffline : CommentText.waitingHint)
            }
          }
        }
        .listRowBackground(Paper.surface)
      }
      Section {
        if let notice = panel.notice {
          Text(notice).font(.footnote).foregroundStyle(Paper.warnInk)
        }
        Picker(CommentText.filter, selection: $status) {
          ForEach(CommentStatus.allCases) { status in
            Text(title(of: status)).tag(status)
          }
        }
        .pickerStyle(.segmented)
        if model.isSaved, model.phase == .loaded {
          VStack(alignment: .leading, spacing: 4) {
            ForEach(OfflineText.comments(model.saved, shown: model.target.version), id: \.self) { Text($0) }
          }
          .font(.footnote)
          .foregroundStyle(Paper.infoInk)
          .accessibilityElement(children: .combine)
        }
        if let listing = model.listing {
          if !listing.seesEveryone {
            Text(CommentText.ownOnly).font(.footnote).foregroundStyle(Paper.textSecondary)
          }
          if listing.mayComment {
            NavigationLink(value: CommentRoute.compose) {
              Label(CommentText.commentOnDocument, systemImage: "square.and.pencil")
                .foregroundStyle(Paper.action)
            }
            if let passages = panel.passages { PhraseButton(passages: passages, panel: panel, container: container) }
          } else {
            Text(CommentText.notAllowed).font(.footnote).foregroundStyle(Paper.textSecondary)
          }
        }
      }
      .listRowBackground(Paper.surface)
      if case .failed(let text) = model.phase {
        ListMessage(title: nil, message: text, tone: Paper.dangerInk, actionTitle: PhoneText.tryAgain) {
          Task { await model.reload() }
        }
        .listRowBackground(Paper.surface)
      } else if model.phase == .unavailable {
        ListMessage(title: nil, message: CommentText.unavailable)
          .listRowBackground(Paper.surface)
      } else if model.listing == nil {
        ProgressView().frame(maxWidth: .infinity).listRowBackground(Paper.surface)
      }
      if !unsent.isEmpty {
        Section(CommentText.unsentPassages) {
          ForEach(unsent, id: \.self) { anchor in
            NavigationLink(value: CommentRoute.passage(PassageSelection(anchor: anchor))) {
              CommentQuote(quote: anchor.exact, stale: false, lines: 2)
            }
          }
        }
        .listRowBackground(Paper.surface)
      }
      if let listing = model.listing {
        rows(CommentText.onPassages, listing.passages(status))
        rows(CommentText.onDocument, listing.documents(status))
        if listing.passages(status).isEmpty, listing.documents(status).isEmpty {
          ListMessage(title: nil, message: CommentText.empty(status)).listRowBackground(Paper.surface)
        }
      }
    }
    .scrollContentBackground(.hidden)
    .background(Paper.canvas)
    .navigationTitle(CommentText.title)
    .navigationBarTitleDisplayMode(.inline)
    .refreshable { await model.reload() }
    .onAppear {
      unsent = model.unsentPassages()
      model.readWaiting()
    }
    .confirmationDialog(
      discarding?.mayHaveBeenSent == true ? CommentText.sentDiscardTitle : CommentText.discardTitle,
      isPresented: Binding(get: { discarding != nil }, set: { if !$0 { discarding = nil } }),
      titleVisibility: .visible, presenting: discarding
    ) { comment in
      Button(CommentText.discard, role: .destructive) { model.discard(comment) }
      Button(PhoneText.cancel, role: .cancel) {}
    }
    .task { await model.reload() }
  }

  private func discardButton(_ comment: WaitingComment) -> some View {
    Button {
      discarding = comment
    } label: {
      Label(CommentText.discard, systemImage: "trash")
    }
    .tint(Paper.dangerInk)
  }

  @ViewBuilder
  private func rows(_ title: String, _ threads: [CommentThread]) -> some View {
    if !threads.isEmpty {
      Section(title) {
        ForEach(threads) { thread in
          NavigationLink(value: CommentRoute.thread(thread.id)) { CommentRow(thread: thread) }
        }
      }
      .listRowBackground(Paper.surface)
    }
  }
}

struct WaitingCommentRow: View {
  let comment: WaitingComment
  let here: Bool
  let offline: Bool

  private var ink: Color {
    switch comment.state {
    case .refused: Paper.dangerInk
    case .unconfirmed: Paper.warnInk
    default: Paper.textSecondary
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 4) {
      if let anchor = comment.anchor { CommentQuote(quote: anchor.exact, stale: false, lines: 2) }
      Text(comment.text.prefix(400))
        .font(.subheadline)
        .foregroundStyle(Paper.text)
        .lineLimit(3)
      let kind = metaLine([
        comment.place.threadID == nil ? nil : CommentText.reply, here ? nil : CommentText.otherPage,
      ])
      if !kind.isEmpty { Text(kind).font(.caption).foregroundStyle(Paper.textMuted) }
      Text(CommentText.state(comment.state, offline: offline)).font(.caption).foregroundStyle(ink)
    }
    .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
    .contentShape(Rectangle())
    .accessibilityElement(children: .combine)
  }
}

private struct CommentRow: View {
  let thread: CommentThread

  var body: some View {
    VStack(alignment: .leading, spacing: 4) {
      if let quote = thread.quote { CommentQuote(quote: quote, stale: thread.stale, lines: 2) }
      if let title = thread.title {
        Text(title).font(.subheadline.weight(.semibold)).foregroundStyle(Paper.text)
      }
      Text(thread.body.prefix(400))
        .font(.subheadline)
        .foregroundStyle(Paper.text)
        .lineLimit(3)
      Text(
        metaLine([
          thread.authorName, RelativeStamp.text(thread.createdAt), thread.version.map(CommentText.version),
          thread.replies.isEmpty ? nil : CommentText.replies(thread.replies.count),
        ])
      )
      .font(.caption)
      .foregroundStyle(Paper.textMuted)
    }
    .padding(.vertical, 4)
    .accessibilityElement(children: .combine)
  }
}

struct CommentQuote: View {
  let quote: String
  let stale: Bool
  var lines: Int?

  var body: some View {
    VStack(alignment: .leading, spacing: 4) {
      QuoteFrame {
        Text(quote)
          .font(.subheadline.italic())
          .foregroundStyle(Paper.textSecondary)
          .lineLimit(lines)
      }
      if stale {
        Label(CommentText.stale, systemImage: "exclamationmark.triangle")
          .font(.caption)
          .foregroundStyle(Paper.warnInk)
      }
    }
  }
}

private struct CommentThreadView: View {
  let model: ArtifactCommentsModel
  let panel: CommentsPanel
  let container: CommentsContainer
  let threadID: String

  @State private var settled = false

  var body: some View {
    ScrollView {
      if let thread = model.thread(threadID) {
        VStack(alignment: .leading, spacing: 16) {
          if let quote = thread.quote { CommentQuote(quote: quote, stale: thread.stale) }
          if thread.isPassage, let passages = panel.passages {
            PassagePlaceView(place: passages.places[thread.id]) { panel.request = .show(thread.id) }
          }
          if let title = thread.title {
            Text(title).font(.headline).foregroundStyle(Paper.text).accessibilityAddTraits(.isHeader)
          }
          CommentMessage(
            author: thread.authorName, createdAt: thread.createdAt, version: thread.version, text: thread.body)
          status(thread)
          actions(thread)
          ForEach(thread.replies) { reply in
            Divider()
            CommentMessage(author: reply.authorName, createdAt: reply.createdAt, version: nil, text: reply.body)
          }
        }
        .padding(16)
        .frame(maxWidth: .infinity, alignment: .leading)
      } else {
        ListMessage(title: nil, message: CommentText.threadGone)
      }
    }
    .background(Paper.canvas)
    .navigationTitle(CommentText.title)
    .navigationBarTitleDisplayMode(.inline)
    .safeAreaInset(edge: .bottom, spacing: 0) {
      let composer = model.composer(threadID: threadID)
      Group {
        if model.mayComment, model.thread(threadID) != nil {
          CommentComposerView(composer: composer, placeholder: CommentText.replyPlaceholder)
        } else {
          ClosedComposerView(composer: composer, explain: model.listing?.mayComment == false)
        }
      }
      .padding(12)
      .background(Paper.surface)
    }
    .task { await model.refresh(threadID: threadID) }
    .task {
      try? await Task.sleep(for: CommentsPanel.settle)
      settled = true
    }
    .refreshable { await model.refresh(threadID: threadID) }
    .alert(title(asking), isPresented: askShown, presenting: asking) { ask in
      if ask.action == .markAddressed || ask.action == .dismiss {
        TextField(CommentText.note, text: Binding(get: { model.askNote }, set: { model.askNote = $0 }))
      }
      Button(PhoneText.cancel, role: .cancel) {}
      Button(CommentText.action(ask.action)) {
        let note = model.askNote
        Task { await model.change(ask.action, threadID: threadID, version: ask.version, note: note) }
      }
    }
  }

  private var asking: CommentAsk? {
    model.asking.flatMap { $0.threadID == threadID ? $0 : nil }
  }

  private var askShown: Binding<Bool> {
    Binding(
      get: { settled && panel.container == container && asking != nil },
      set: { if !$0, panel.container == container { model.asking = nil } })
  }

  private func title(_ ask: CommentAsk?) -> String {
    guard let ask else { return "" }
    if ask.action == .markAddressed, let version = ask.version { return CommentText.markAddressedIn(version) }
    return CommentText.action(ask.action)
  }

  @ViewBuilder
  private func status(_ thread: CommentThread) -> some View {
    if thread.shelf != .open {
      VStack(alignment: .leading, spacing: 4) {
        Text(
          thread.shelf == .addressed
            ? thread.addressedInVersion.map(CommentText.addressedIn) ?? CommentText.addressed
            : thread.shelf.title
        )
        .font(.footnote.weight(.semibold))
        .foregroundStyle(Paper.successInk)
        if let note = thread.statusNote {
          Text(CommentText.notePrefix(note)).font(.footnote).foregroundStyle(Paper.textSecondary)
        }
      }
    }
  }

  @ViewBuilder
  private func actions(_ thread: CommentThread) -> some View {
    let available = model.actions(thread)
    if !available.isEmpty {
      ViewThatFits(in: .horizontal) {
        HStack(spacing: 8) { buttons(available) }
        VStack(alignment: .leading, spacing: 8) { buttons(available) }
      }
      .disabled(model.changing != nil)
    }
    if let notice = model.notices[threadID] {
      Text(notice).font(.footnote).foregroundStyle(Paper.dangerInk)
    }
  }

  private func buttons(_ available: [CommentAction]) -> some View {
    ForEach(available, id: \.self) { action in
      Button(CommentText.action(action)) { Task { await ask(action) } }
        .buttonStyle(.bordered)
        .frame(minHeight: 44)
    }
  }

  private func ask(_ action: CommentAction) async {
    model.askNote = ""
    let turn = panel.turn
    switch action {
    case .reopen:
      await model.change(.reopen, threadID: threadID)
    case .markAddressed:
      guard let head = await model.headVersion(for: threadID) else { return }
      guard panel.turn == turn else { return }
      model.asking = CommentAsk(threadID: threadID, action: action, version: head)
    case .dismiss, .withdraw:
      model.asking = CommentAsk(threadID: threadID, action: action)
    }
  }
}

private struct CommentMessage: View {
  let author: String
  let createdAt: String?
  let version: Int?
  let text: String

  var body: some View {
    VStack(alignment: .leading, spacing: 6) {
      Text(metaLine([author, RelativeStamp.text(createdAt), version.map(CommentText.version)]))
        .font(.footnote)
        .foregroundStyle(Paper.textMuted)
      MarkdownBlocksView(blocks: CommentMarkdown.blocks(text))
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }
}

private struct CommentComposeView: View {
  let model: ArtifactCommentsModel

  var body: some View {
    let composer = model.composer(threadID: nil)
    ScrollView {
      VStack(alignment: .leading, spacing: 12) {
        Text(CommentText.scope(composer.target))
          .font(.footnote)
          .foregroundStyle(Paper.textSecondary)
        if composer.phase == .editing, composer.target.version != composer.shown.version {
          Text(CommentText.startedOn(composer.target.version, shown: composer.shown.version))
            .font(.footnote)
            .foregroundStyle(Paper.warnInk)
          Button(CommentText.useVersion(composer.shown.version)) { composer.useShownVersion() }
            .font(.footnote)
        }
      }
      .padding(16)
      .frame(maxWidth: .infinity, alignment: .leading)
    }
    .background(Paper.canvas)
    .navigationTitle(CommentText.commentOnDocument)
    .navigationBarTitleDisplayMode(.inline)
    .safeAreaInset(edge: .bottom, spacing: 0) {
      Group {
        if model.mayComment {
          CommentComposerView(
            composer: composer, placeholder: CommentText.commentPlaceholder, focusesOnOpen: true)
        } else {
          ClosedComposerView(composer: composer, explain: model.listing?.mayComment == false)
        }
      }
      .padding(12)
      .background(Paper.surface)
    }
  }
}

struct ClosedComposerView: View {
  let composer: CommentComposer
  let explain: Bool

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      if explain {
        Text(CommentText.notAllowed).font(.footnote).foregroundStyle(Paper.textSecondary)
      }
      if let message = composer.message {
        Text(message).font(.footnote).foregroundStyle(Paper.dangerInk)
      }
      if composer.hasText {
        Text(CommentText.savedText).font(.footnote.weight(.semibold)).foregroundStyle(Paper.textSecondary)
        ScrollView {
          Text(composer.text)
            .font(.body)
            .foregroundStyle(Paper.text)
            .textSelection(.enabled)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(maxHeight: 160)
      }
    }
    .frame(maxWidth: .infinity, alignment: .leading)
    .task(id: ObjectIdentifier(composer)) { composer.restore() }
  }
}

struct CommentComposerView: View {
  let composer: CommentComposer
  let placeholder: String
  var lines: ClosedRange<Int> = 1...6
  var focusesOnOpen = false
  @FocusState private var focused: Bool
  @Environment(\.verticalSizeClass) private var heightClass
  @State private var suggestionsHeight: CGFloat = 0

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      if !composer.suggestions.isEmpty { suggestions }
      if !composer.mentions.isEmpty, !tight { chips }
      let layout =
        tight ? AnyLayout(HStackLayout(spacing: 8)) : AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
      layout {
        TextField(
          placeholder, text: Binding(get: { composer.text }, set: { composer.edit($0) }), axis: .vertical
        )
        .lineLimit(tight ? 1...1 : lines)
        .focused($focused)
        .padding(10)
        .background(RoundedRectangle(cornerRadius: 10).fill(Paper.surfaceSunken))
        .overlay(RoundedRectangle(cornerRadius: 10).stroke(Paper.border))
        .disabled(composer.phase != .editing)
        if !tight { notes }
        controls.fixedSize(horizontal: tight, vertical: false)
      }
    }
    .task(id: ObjectIdentifier(composer)) {
      composer.restore()
      if focusesOnOpen { focused = true }
    }
    .onChange(of: composer.savedCount) { _, _ in
      focused = false
      announce(composer.isQueued ? CommentText.sendsWhenOnline : CommentText.keptUnconfirmed)
    }
    .onDisappear { composer.flush() }
    .onChange(of: composer.postedCount) { _, _ in if composer.threadID != nil { announce(CommentText.posted) } }
    .onChange(of: composer.phase) { _, _ in if let text = phaseText { announce(text) } }
  }

  private var tight: Bool { heightClass == .compact && focused && !composer.suggestions.isEmpty }

  private var suggestions: some View {
    ScrollView {
      suggestionRows
        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { suggestionsHeight = $0 }
    }
    .frame(height: min(max(suggestionsHeight, 44), tight ? 64 : 176))
  }

  private var suggestionRows: some View {
    VStack(alignment: .leading, spacing: 0) {
      ForEach(composer.suggestions) { person in
        Button {
          composer.addMention(person)
        } label: {
          VStack(alignment: .leading, spacing: 2) {
            Text(person.name).font(.subheadline).foregroundStyle(Paper.text)
            if let email = person.email {
              Text(email).font(.caption).foregroundStyle(Paper.textMuted)
            }
          }
          .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
          .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
      }
    }
  }

  private var chips: some View {
    ScrollView(.horizontal, showsIndicators: false) {
      HStack(spacing: 6) {
        ForEach(composer.mentions) { person in
          Button {
            composer.removeMention(person)
          } label: {
            Label("@\(person.name)", systemImage: "xmark.circle.fill")
              .font(.footnote)
              .padding(.horizontal, 10)
              .frame(minHeight: 44)
              .background(Capsule().fill(Paper.actionTint))
          }
          .buttonStyle(.plain)
          .foregroundStyle(Paper.action)
          .accessibilityLabel(CommentText.removeMention(person.name))
          .disabled(composer.phase != .editing)
        }
      }
    }
  }

  @ViewBuilder
  private var notes: some View {
    if let message = composer.message {
      Text(message).font(.footnote).foregroundStyle(Paper.dangerInk)
    }
    if composer.tooLong {
      Text(CommentText.tooLong).font(.footnote).foregroundStyle(Paper.dangerInk)
    }
    if composer.tooManyMentions {
      Text(CommentText.tooManyMentions).font(.footnote).foregroundStyle(Paper.dangerInk)
    }
    if composer.draftFailed {
      Text(CommentText.draftNotSaved).font(.footnote).foregroundStyle(Paper.warnInk)
    }
    if let text = phaseText {
      Text(text).font(.footnote).foregroundStyle(Paper.textSecondary)
    }
    if composer.savesForLater, composer.phase == .editing, composer.hasText, !composer.draftFailed {
      Text(
        composer.isQueued
          ? CommentText.sendsWhenOnline
          : composer.mayHaveBeenSent ? CommentText.keptUnconfirmed : CommentText.notQueuedHint
      ).font(.footnote).foregroundStyle(Paper.textSecondary)
    }
  }

  private var phaseText: String? {
    switch composer.phase {
    case .editing: nil
    case .sending: CommentText.sending
    case .checking: CommentText.checking
    case .unconfirmed(let checked): checked ? CommentText.notPosted : CommentText.couldNotCheck
    }
  }

  private var controls: some View {
    HStack(spacing: 12) {
      if case .unconfirmed = composer.phase {
        Button(CommentText.edit) { composer.editAgain() }
        Spacer()
        Button(PhoneText.tryAgain) { composer.tryAgain() }
          .disabled(composer.savesForLater)
          .buttonStyle(.borderedProminent)
          .tint(Paper.actionFill)
          .foregroundStyle(Paper.actionInk)
      } else if composer.savesForLater {
        Spacer()
        if !composer.isQueued {
          Button(CommentText.send) { composer.sendLater() }
            .buttonStyle(.borderedProminent)
            .tint(Paper.actionFill)
            .foregroundStyle(Paper.actionInk)
            .disabled(!composer.canSave)
        }
      } else {
        Button {
          composer.startMention()
          focused = true
        } label: {
          Image(systemName: "at").frame(minWidth: 44, minHeight: 44)
        }
        .accessibilityLabel(CommentText.mention)
        .disabled(composer.phase != .editing)
        Spacer()
        if composer.phase != .editing { ProgressView() }
        Button(CommentText.post) { composer.send() }
          .buttonStyle(.borderedProminent)
          .tint(Paper.actionFill)
          .foregroundStyle(Paper.actionInk)
          .disabled(!composer.canSend)
      }
    }
    .frame(minHeight: 44)
  }

  private func announce(_ text: String) {
    UIAccessibility.post(notification: .announcement, argument: text)
  }
}

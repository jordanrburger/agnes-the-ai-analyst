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
  }
}

struct CommentsContent: View {
  let panel: CommentsPanel
  let container: CommentsContainer
  var edges: Edge.Set = []

  @Environment(\.scenePhase) private var scenePhase
  @State private var link: URL?
  @AccessibilityFocusState private var doneFocused: Bool

  var body: some View {
    @Bindable var panel = panel
    NavigationStack(path: Binding(get: { panel.path }, set: { panel.setPath($0, from: container) })) {
      Group {
        if let model = panel.model {
          CommentListView(
            model: model, passages: panel.passages, notice: panel.notice, onFound: { show([.passage($0)]) },
            status: $panel.status
          )
          .id(model.id)
        } else {
          ProgressView()
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(Paper.canvas)
        }
      }
      .ignoresSafeArea(.container, edges: edges)
      .toolbar { done }
      .navigationDestination(for: CommentRoute.self) { route in
        if let model = panel.model {
          destination(route, model)
            .id(route)
            .ignoresSafeArea(.container, edges: edges)
            .toolbar { done }
        }
      }
    }
    .tint(Paper.action)
    .environment(
      \.openURL,
      OpenURLAction { url in
        if CommentMarkdown.mayOpen(url) { link = url }
        return .handled
      }
    )
    .alert(
      link.map { PhoneText.openDestination(ArtifactReading.destination($0)) } ?? "",
      isPresented: Binding(get: { link != nil }, set: { if !$0 { link = nil } }),
      presenting: link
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
      doneFocused = true
    }
  }

  private var done: some ToolbarContent {
    ToolbarItem(placement: .topBarTrailing) {
      Button(CommentText.done) { panel.request = .done }
        .accessibilityFocused($doneFocused)
    }
  }

  @ViewBuilder
  private func destination(_ route: CommentRoute, _ model: ArtifactCommentsModel) -> some View {
    switch route {
    case .thread(let id):
      CommentThreadView(model: model, passages: panel.passages, threadID: id) { panel.request = .show($0) }
    case .passage(let selection):
      PassageComposeView(model: model, selection: selection) {
        posted()
      } onDocument: {
        show([.compose])
      }
    case .compose:
      CommentComposeView(model: model) { posted() }
    }
  }

  private func posted() {
    panel.status = .open
    show([])
  }

  private func show(_ path: [CommentRoute]) { panel.setPath(path, from: container) }
}

private struct CommentListView: View {
  let model: ArtifactCommentsModel
  let passages: PassageReader?
  let notice: String?
  let onFound: (PassageSelection) -> Void
  @Binding var status: CommentStatus
  @State private var unsent: [PassageAnchor] = []

  private func title(of status: CommentStatus) -> String {
    let open = model.listing?.openCount ?? 0
    return status == .open && open > 0 ? "\(status.title) (\(open))" : status.title
  }

  var body: some View {
    List {
      Section {
        if let notice {
          Text(notice).font(.footnote).foregroundStyle(Paper.warnInk)
        }
        Picker(CommentText.filter, selection: $status) {
          ForEach(CommentStatus.allCases) { status in
            Text(title(of: status)).tag(status)
          }
        }
        .pickerStyle(.segmented)
        if let listing = model.listing {
          if !listing.seesEveryone {
            Text(CommentText.ownOnly).font(.footnote).foregroundStyle(Paper.textSecondary)
          }
          if listing.mayComment {
            NavigationLink(value: CommentRoute.compose) {
              Label(CommentText.commentOnDocument, systemImage: "square.and.pencil")
                .foregroundStyle(Paper.action)
            }
            if let passages { PhraseButton(passages: passages, onFound: onFound) }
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
    .onAppear { unsent = model.unsentPassages() }
    .task { await model.reload() }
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
  let passages: PassageReader?
  let threadID: String
  let onShow: (String) -> Void

  @State private var asking: CommentAction?
  @State private var version: Int?
  @State private var note = ""

  var body: some View {
    ScrollView {
      if let thread = model.thread(threadID) {
        VStack(alignment: .leading, spacing: 16) {
          if let quote = thread.quote { CommentQuote(quote: quote, stale: thread.stale) }
          if thread.isPassage, let passages {
            PassagePlaceView(place: passages.places[thread.id]) { onShow(thread.id) }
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
    .refreshable { await model.refresh(threadID: threadID) }
    .alert(
      title(asking), isPresented: Binding(get: { asking != nil }, set: { if !$0 { asking = nil } }), presenting: asking
    ) { action in
      if action == .markAddressed || action == .dismiss {
        TextField(CommentText.note, text: $note)
      }
      Button(PhoneText.cancel, role: .cancel) {}
      Button(CommentText.action(action)) {
        let version = version
        let note = note
        Task { await model.change(action, threadID: threadID, version: version, note: note) }
      }
    }
  }

  private func title(_ action: CommentAction?) -> String {
    guard let action else { return "" }
    if action == .markAddressed, let version { return CommentText.markAddressedIn(version) }
    return CommentText.action(action)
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
    note = ""
    version = nil
    switch action {
    case .reopen:
      await model.change(.reopen, threadID: threadID)
    case .markAddressed:
      guard let head = await model.headVersion(for: threadID) else { return }
      version = head
      asking = action
    case .dismiss, .withdraw:
      asking = action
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
  let onPosted: () -> Void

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
    .onChange(of: composer.postedCount) { _, _ in onPosted() }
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
    .task { composer.restore() }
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
    .task {
      composer.restore()
      if focusesOnOpen { focused = true }
    }
    .onDisappear { composer.flush() }
    .onChange(of: composer.postedCount) { _, _ in announce(CommentText.posted) }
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
          .buttonStyle(.borderedProminent)
          .tint(Paper.actionFill)
          .foregroundStyle(Paper.actionInk)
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

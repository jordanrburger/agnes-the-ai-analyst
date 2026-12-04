import AgnesCore
import SwiftUI
import UIKit
import WebKit

struct ArtifactScreen: View {
  @Environment(AppModel.self) private var app
  @Environment(\.pushArtifact) private var push
  @Environment(\.commentsColumn) private var column
  @Environment(\.spaceBeside) private var spaceBeside
  @Environment(\.spaceListBeside) private var spaceListBeside
  let route: ArtifactRoute
  let api: AgnesAPI

  @State private var info: ArtifactInfo?
  @State private var pages: [ArtifactPageInfo] = []
  @State private var pageID: String?
  @State private var webLoaded = false
  @State private var openings = ArtifactOpenings()
  @State private var failure: String?
  @State private var protected = false
  @State private var fragment: String?
  @State private var attempt = 0
  @State private var opener = ArtifactLinkOpener()
  @State private var handle = ReaderHandle()
  @State private var arrival: ArtifactRoute?
  @State private var pinnedVersion: Int?
  @State private var homeIsIndex = false
  @State private var homeRead = false
  @State private var shown: LoadKey?
  @State private var pageCheck: Task<Void, Never>?
  @State private var checking = false
  @State private var tapToken = 0
  @State private var panel = CommentsPanel()
  @AccessibilityFocusState private var commentsFocused: Bool
  @State private var commentLink: URL?
  @State private var linkedComment: CommentLink?
  @State private var passages = PassageReader()
  @State private var revealing: String?
  @State private var capturing = false
  @State private var passageNotice: String?
  @State private var offline = OfflineFallback()
  @State private var patient = false
  @State private var pathLost = false
  @State private var waitingComment: WaitingComment?
  @State private var askingAgnes = false

  init(route: ArtifactRoute, api: AgnesAPI) {
    self.route = route
    self.api = api
    _pageID = State(initialValue: route.pageID)
    _fragment = State(initialValue: route.fragment)
    _pinnedVersion = State(initialValue: route.version)
    _linkedComment = State(initialValue: route.comment)
    _arrival = State(initialValue: route)
    _waitingComment = State(initialValue: route.waiting)
    _homeIsIndex = State(initialValue: route.spaceIndex && route.pageID == nil && route.version == nil)
  }

  var body: some View {
    ZStack {
      Paper.canvas.ignoresSafeArea()
      OfflineOwnerView(fallback: offline).frame(width: 0, height: 0).accessibilityHidden(true)
      if let online = offline.online {
        reader(online)
          .opacity(showsLive && webLoaded ? 1 : 0)
          .allowsHitTesting(showsLive)
          .accessibilityHidden(!showsLive)
      }
      if let savedContent, let reader = offline.reader {
        VStack(spacing: 0) {
          OfflineBanner(
            manifest: savedCopy?.manifest.copyID == savedContent.manifest.copyID
              ? savedCopy?.manifest ?? savedContent.manifest : savedContent.manifest,
            pageID: pageID,
            offersUpdate: opening.updateOffered || app.offline.network.reachable, onUpdate: updateSaved)
          OfflineReaderPane(
            reader: reader, fragment: fragment,
            onOpen: openSavedReader,
            onRetry: { offline.retryReader() }
          )
          .id(ObjectIdentifier(reader))
        }
      } else if let index = offline.index {
        VStack(spacing: 0) {
          if let savedCopy {
            OfflineBanner(
              manifest: savedCopy.manifest, pageID: nil,
              offersUpdate: opening.updateOffered || app.offline.network.reachable, onUpdate: updateSaved, isList: true)
          }
          if SpaceBeside.shows(route.id, beside: spaceBeside, listed: spaceListBeside, needsList: true) {
            SpaceBesideNote()
          } else {
            SpaceIndexScreen(spaceID: route.id, api: api, stored: savedCopy?.manifest.index ?? index)
          }
        }
      } else if case .locked(let access) = opening.phase {
        ListMessage(title: nil, message: OfflineText.locked(access), actionTitle: PhoneText.tryAgain) { attempt += 1 }
      } else if protected {
        ListMessage(title: nil, message: PhoneText.artifactProtected, actionTitle: PhoneText.openInSafari) {
          if let link = openedLink ?? currentReaderLink { HandOffs.shared.open(link) }
        }
      } else if opening.phase == .closed {
        ListMessage(
          title: nil, message: failure ?? closedText, tone: Paper.dangerInk, actionTitle: PhoneText.tryAgain
        ) { attempt += 1 }
      } else if homeIsIndex, pageID == nil, pinnedVersion == nil {
        if SpaceBeside.shows(route.id, beside: spaceBeside, listed: spaceListBeside, needsList: false) {
          SpaceBesideNote()
        } else {
          SpaceIndexScreen(spaceID: route.id, api: api)
        }
      } else if let failure {
        LoadFailure(message: failure, prefix: nil) { attempt += 1 }
      } else if !webLoaded {
        ReaderSkeleton()
      }
    }
    .overlay(alignment: .top) {
      if opener.resolving || checking { ResolvingBadge() }
    }
    .overlay(alignment: .bottom) {
      VStack(spacing: 8) {
        if let passageNotice { PassageNotice(text: passageNotice) }
        if passages.hasSelection, documentShown, comments?.mayComment == true {
          PassageCommentButton(busy: capturing, action: commentOnSelection)
        }
      }
      .padding(.bottom, 12)
      .padding(.horizontal, 16)
    }
    .task(id: passageNotice) {
      guard passageNotice != nil else { return }
      try? await Task.sleep(for: .seconds(6))
      if !Task.isCancelled { passageNotice = nil }
    }
    .safeAreaInset(edge: .top, spacing: 0) {
      if let offlineOrigin { OfflineSpaceBanner(spaceID: route.id, origin: offlineOrigin) }
    }
    .safeAreaInset(edge: .top, spacing: 0) {
      if let comments, !comments.savesForLater, !comments.waiting.isEmpty {
        WaitingCommentsBanner(count: comments.waiting.count) { openComments() }
      }
    }
    .serverBanner(shown: showsLive && webLoaded)
    .onServerReturn {
      if ServerText.isCalm(failure) { attempt += 1 }
      if let comments { Task { await comments.serverReturned() } }
    }
    .onAppear {
      handle.artifactID = route.id
      handle.origin = offlineOrigin
      handle.version = { pinnedVersion }
      handle.land = land
      handle.close = closeComments
      app.links.appeared(handle)
    }
    .onDisappear {
      app.links.disappeared(handle)
      stopPendingTaps()
    }
    .navigationTitle(info?.title ?? route.title)
    .navigationBarTitleDisplayMode(.inline)
    .toolbar {
      ToolbarItemGroup(placement: .topBarTrailing) {
        if let comments, comments.phase != .unavailable { commentsButton(comments) }
        if !shownPages.isEmpty { contentsMenu }
        if currentReaderLink != nil || offersSaving { moreMenu }
        AskAgnesToolbarButton(about: agnesContext != nil) { askingAgnes = true }
      }
    }
    .sheet(isPresented: $askingAgnes) {
      AgnesComposerSheet(context: agnesContext)
    }
    .task(id: loadKey) {
      let key = loadKey
      guard shown != key else { return }
      if offline.showPage(pageID, pinned: pinnedVersion) {
        shown = key
        return
      }
      let eager = patient
      patient = false
      offline.onSaved = savedShown
      let running = await offline.begin(
        app.offline, artifactID: route.id, origin: offlineOrigin, pageID: pageID, pinned: pinnedVersion, patient: eager)
      guard !Task.isCancelled else { return }
      let online = offline.run(running) { if await load(running) { shown = key } }
      await withTaskCancellationHandler {
        await online.value
      } onCancel: {
        Task { @MainActor in offline.leave(running) }
      }
      if !Task.isCancelled, comments == nil { closeComments() }
    }
    .onChange(of: readsOnline ? route.id : listedHere, initial: true) { _, opened in
      guard openings.counts(opened) else { return }
      let api = api
      let id = route.id
      let openings = app.openings
      let origin = offlineOrigin
      app.offline.reportOpening(id, origin: origin) {
        try await api.artifactOpened(id: id)
        if let origin { await openings.reported(id, origin: origin) }
      }
    }
    .onChange(of: openedHere, initial: true) { _, opened in
      guard opened, let offlineOrigin else { return }
      app.openings.note(
        route.id, title: info?.title ?? savedCopy?.manifest.facts.title ?? route.title,
        isSpace: homeIsIndex || offline.index != nil, online: readsOnline || listedHere != nil, origin: offlineOrigin)
    }
    .task(id: readHere) {
      if let readHere, let offlineOrigin { await app.offline.stayed(readHere, origin: offlineOrigin) }
    }
    .task(id: comments?.id) {
      await comments?.reload()
      guard let comments, !Task.isCancelled else { return }
      await openWaitingComment(comments)
      await openLinkedComment(comments)
    }
    .task(id: savedReading) {
      if let savedContent { await readSavedComments(savedContent) }
    }
    .onChange(of: savedContent == nil) { _, closed in
      guard closed, let comments, comments.isSaved || offline.index != nil || opening.phase == .closed || isLocked else { return }
      closeComments()
      self.comments = nil
    }
    .onChange(of: app.offline.commentsRevision) { _, _ in
      if let comments, comments.isSaved { Task { await comments.reload() } }
    }
    .onChange(of: app.commentDrafts.turn) { _, _ in comments?.outboxChanged() }
    .onChange(of: app.outbox.posted) { _, posted in
      guard let comments, posted?.artifactID == route.id, posted?.origin == offlineOrigin else { return }
      Task { await comments.reload() }
    }
    .onChange(of: comments?.isSaved == false ? comments?.listing : nil, initial: true) { _, listing in
      guard let listing, let offlineOrigin else { return }
      let ask = app.offline.ask(offlineOrigin)
      Task {
        if !listing.seesEveryone { await app.offline.narrowComments(route.id, origin: offlineOrigin, ask: ask) }
        app.offline.refreshComments(route.id, origin: offlineOrigin)
      }
    }
    .onChange(of: comments?.denied == true) { _, denied in
      guard denied, let offlineOrigin else { return }
      let ask = app.offline.ask(offlineOrigin)
      Task { await app.offline.dropComments(route.id, origin: offlineOrigin, ask: ask) }
    }
    .task(id: commentsDisconnected) {
      if commentsDisconnected { try? await Task.sleep(for: .seconds(2)) }
      guard !Task.isCancelled else { return }
      pathLost = commentsDisconnected
      comments?.disconnected = commentsDisconnected
    }
    .onChange(of: comments?.mayComment == true ? offline.reader.map(ObjectIdentifier.init) : nil, initial: true) { _, may in
      offline.reader?.onCommentSelection = may == nil ? nil : commentOnSelection
    }
    .task(id: markKey) {
      if documentShown { await passages.mark(comments?.passageMarks ?? []) }
    }
    .sheet(isPresented: sheetShown, onDismiss: sheetClosed) {
      ArtifactCommentsSheet(panel: panel)
    }
    .onChange(of: panel.request) { _, request in
      guard let request else { return }
      panel.request = nil
      answer(request)
    }
    .onChange(of: documentShown, initial: true) { _, shown in panel.passages = shown ? passages : nil }
    .onChange(of: column != nil, initial: true) { _, offered in
      panel.move(to: offered ? .column : .sheet)
      if panel.isOpen { column?.claim(panel, route: route) }
    }
    .onChange(of: app.loginRevision) { _, _ in
      closeComments()
      offline.close()
    }
    .onChange(of: openedLink) { _, link in
      if link == nil { arrival = nil }
    }
    .onChange(of: savedCopy) { _, _ in offline.reassess() }
    .onChange(of: savedRefusal) { _, refusal in
      if let refusal { passageNotice = OfflineText.refused(refusal) }
    }
  }

  private var opening: OfflineOpening { offline.opening }

  private var isLocked: Bool {
    if case .locked = opening.phase { return true }
    return false
  }

  private var documentShown: Bool { offline.showsSaved ? offline.reader?.phase == .shown : webLoaded }

  private var commentsDisconnected: Bool {
    !app.offline.network.reachable && offlineOrigin.flatMap { app.offline.offered($0) } == true
  }

  private var savedReading: SavedReading? {
    savedContent.map {
      SavedReading(
        content: ObjectIdentifier($0), reachable: app.offline.network.reachable, answered: opening.updateOffered,
        active: app.sceneActive)
    }
  }

  private var savedContent: OfflineContent? { offline.content }

  private var showsLive: Bool {
    guard !offline.showsSaved, !showsIndex, !protected, failure == nil else { return false }
    switch opening.phase {
    case .locked, .closed: return false
    default: return true
    }
  }

  private var offersSaving: Bool {
    guard let offlineOrigin else { return false }
    return app.offline.offersSaving(route.id, origin: offlineOrigin)
  }

  private var showsHistory: Bool {
    guard let pinnedVersion else { return false }
    let head = pageID.map { id in pages.first { $0.id == id }?.headVersion } ?? info?.headVersion
    return head != pinnedVersion
  }

  private var readsOnline: Bool {
    app.sceneActive && webLoaded && showsLive && opening.phase == .online && shown == loadKey
  }

  private var readHere: OfflineRead? {
    guard readsOnline, !showsHistory,
      let version = pageID.map({ id in pages.first { $0.id == id }?.headVersion }) ?? info?.headVersion
    else { return nil }
    return OfflineRead(artifactID: route.id, pageID: pageID, version: version)
  }

  private var listedHere: String? {
    guard app.sceneActive, homeRead, homeIsIndex, pageID == nil, pinnedVersion == nil, opening.phase == .online,
      failure == nil, shown == loadKey
    else { return nil }
    return route.id
  }

  private var openedHere: Bool { readsOnline || listedHere != nil || savedContent != nil || offline.index != nil }

  private var closedText: String {
    offlineOrigin.flatMap { app.offline.offered($0) } == false ? OfflineText.turnedOff : OfflineText.closed
  }

  private var offlineOrigin: String? { app.offlineOrigin(for: api) }

  private var savedCopy: OfflineCopy? {
    offlineOrigin.flatMap { app.offline.copy(route.id, origin: $0) }
  }

  private var savedRefusal: OfflineRefusal? {
    guard let offlineOrigin, case .refused(let refusal) = app.offline.activity(route.id, origin: offlineOrigin) else {
      return nil
    }
    return refusal
  }

  private var showsIndex: Bool {
    offline.index != nil || (homeIsIndex && pageID == nil && pinnedVersion == nil)
  }

  private var shownPages: [PageChoice] {
    guard let saved = savedContent?.manifest ?? (offline.index == nil ? nil : savedCopy?.manifest) else {
      return pages.map { PageChoice(id: $0.id, title: $0.title) }
    }
    return saved.documents.compactMap { document in
      document.pageID.map { PageChoice(id: $0, title: document.title) }
    }
  }

  private func savedShown() {
    shown = loadKey
    failure = nil
    protected = false
    webLoaded = false
    comments = nil
    closeComments()
  }

  private func updateSaved() {
    stopPendingTaps()
    patient = true
    info = nil
    offline.close()
    attempt += 1
  }

  private func readerAnswered(_ bound: Int, _ status: Int, _ signIn: Bool) -> Bool {
    if (200..<300).contains(status) {
      switch offline.answered(bound) {
      case .show:
        fragment = nil
        return true
      case .keepSaved, .stale: return false
      }
    }
    let keeps = offline.readerAnswered(bound, status: status, signIn: signIn)
    guard bound == opening.attempt else { return false }
    if !keeps { refused(status: status, signIn: signIn) }
    return false
  }

  private func readerFailed(_ bound: Int) {
    guard bound == opening.attempt else { return }
    offline.forgetOnline()
    if opening.isWaiting(bound) { offline.fallBack(bound) }
    guard !offline.showsSaved else { return }
    webLoaded = false
    failure = PhoneText.artifactFailed
  }

  private func reader(_ online: OfflineFallback.Online) -> some View {
    let url = online.url
    return ReaderWebView(
      url: url,
      policy: ReaderPolicy(readerURL: info?.readerURL, initial: url, origin: api.origin),
      attempt: online.attempt,
      onFinish: { if $0 == opening.attempt, !offline.showsSaved { webLoaded = true } },
      onFail: readerFailed,
      onAnswer: readerAnswered,
      onPage: { showPage($0, fragment: $1, version: $2, link: $3, leave: $4) },
      onArtifact: { openArtifact($0, url: $1, leave: $2) },
      routesInApp: { app.linkTarget(for: $0)?.link },
      passages: passages,
      mayComment: comments?.mayComment == true,
      onPassage: openThread,
      onCommentSelection: commentOnSelection
    )
  }

  private var moreMenu: some View {
    Menu {
      if let offlineOrigin, offersSaving {
        OfflineControl(
          artifactID: route.id, origin: offlineOrigin, historical: showsHistory && !homeIsIndex && offline.index == nil)
      }
      if let link = currentReaderLink {
        Section {
          ShareLink(item: link) { Label(PhoneText.share, systemImage: "square.and.arrow.up") }
          Button {
            HandOffs.shared.open(link)
          } label: {
            Label(PhoneText.openInSafari, systemImage: "safari")
          }
        }
      }
    } label: {
      OfflineMenuLabel(artifactID: route.id, origin: offersSaving ? offlineOrigin : nil)
    }
  }

  private func openSavedReader() {
    offline.openReader(
      fragment: fragment, instance: api.origin, passages: passages, onPassage: openThread, onLink: openSavedLink)
    offline.reader?.onCommentSelection = comments?.mayComment == true ? commentOnSelection : nil
  }

  private func commentTarget(_ content: OfflineContent) -> CommentTarget {
    CommentTarget(
      artifactID: route.id, artifactTitle: content.manifest.facts.title, pageID: content.document.pageID,
      pageTitle: content.document.pageID == nil ? PhoneText.homePage : content.document.title,
      version: content.document.version)
  }

  private func readSavedComments(_ content: OfflineContent) async {
    guard let offlineOrigin else { return }
    let target = commentTarget(content)
    if comments?.target != target || comments?.isSaved == nil {
      panel.documentReplaced()
      revealing = nil
      commentLink = nil
      let library = app.offline
      let pageID = content.document.pageID
      offerComments(target, backend: OfflineCommentsBackend()) {
        await library.comments(content.manifest.artifactID, pageID: pageID, origin: offlineOrigin)
      }
    }
    while app.sceneActive, app.offline.network.reachable, comments?.isSaved == true, !Task.isCancelled {
      let ask = app.offline.ask(offlineOrigin)
      let live = commentsModel(target, backend: api, marksShownVersion: true)
      await live.reload()
      guard !Task.isCancelled, savedContent === content, comments?.isSaved == true else { return }
      if live.phase == .loaded {
        comments?.flushDrafts()
        comments = live
        live.outboxChanged()
        if !live.leaving.isEmpty { await live.reload() }
        return
      }
      if live.phase == .unavailable {
        if live.denied { await app.offline.dropComments(route.id, origin: offlineOrigin, ask: ask) }
        await app.offline.verify(route.id, origin: offlineOrigin)
        app.offline.refreshComments(route.id, origin: offlineOrigin)
        return
      }
      try? await Task.sleep(for: .seconds(30))
    }
  }

  private func openSavedLink(_ link: OfflineLink) {
    switch link {
    case .page(let id, let fragment, let version):
      self.fragment = fragment
      pinnedVersion = version
      pageID = id
    case .artifact(let link):
      guard let offlineOrigin, let route = app.offline.route(for: link, origin: offlineOrigin), let push else {
        passageNotice = OfflineText.notSaved
        return
      }
      push(route)
    case .outside(let url):
      HandOffs.shared.open(url)
    case .notSaved:
      passageNotice = OfflineText.pageNotSaved
    }
  }

  private var comments: ArtifactCommentsModel? {
    get { panel.model }
    nonmutating set { panel.model = newValue }
  }

  private var sheetShown: Binding<Bool> {
    Binding(get: { panel.showsSheet }, set: { if !$0, panel.showsSheet { panel.close() } })
  }

  private func answer(_ request: CommentsRequest) {
    let beside = panel.container == .column
    switch request {
    case .show(let id):
      if beside { return reveal(id) }
      revealing = id
      panel.close()
    case .link(let url):
      commentLink = url
      if beside { openCommentLink() } else { panel.close() }
    case .waiting(let comment):
      openWaiting(comment)
    case .done:
      panel.close()
      guard beside else { return }
      Task {
        try? await Task.sleep(for: .milliseconds(300))
        commentsFocused = true
      }
    }
  }

  private func openWaiting(_ comment: WaitingComment) {
    guard let model = comments else { return }
    let page = comment.place.pageID
    let step = WaitingStep.of(
      here: model.isHere(comment) && (savedContent != nil || !showsHistory), pageID: page,
      saved: savedContent?.manifest, live: !model.savesForLater)
    switch step {
    case .here: panel.setPath([model.open(comment)], from: panel.container)
    case .savedPage: showWaiting(comment, live: false)
    case .online: panel.say(OfflineText.pageNotSaved)
    case .livePage: Task { await findLivePage(of: comment, model: model) }
    }
  }

  private func findLivePage(of comment: WaitingComment, model: ArtifactCommentsModel) async {
    let page = comment.place.pageID
    if let page, savedContent != nil || !pages.contains(where: { $0.id == page }) {
      do {
        let listed = try await api.artifactPages(id: route.id)
        guard comments === model else { return }
        guard listed.contains(where: { $0.id == page }) else { return panel.say(CommentText.targetGone) }
      } catch APIError.unauthorized {
        return app.expire(rejecting: api)
      } catch {
        return panel.say(OfflineText.pageNotSaved)
      }
    }
    showWaiting(comment, live: true)
  }

  private func showWaiting(_ comment: WaitingComment, live: Bool) {
    waitingComment = comment
    stopPendingTaps()
    pinnedVersion = nil
    fragment = nil
    if live, savedContent != nil {
      pageID = comment.place.pageID
      updateSaved()
    } else {
      pageID = comment.place.pageID
    }
  }

  private func openWaitingComment(_ model: ArtifactCommentsModel) async {
    guard waitingComment != nil else { return }
    await panel.waitForSheet()
    guard let comment = waitingComment, comments === model, model.isHere(comment), !Task.isCancelled else { return }
    waitingComment = nil
    let path = model.waiting.contains { $0.id == comment.id } ? [model.open(comment)] : []
    if panel.isOpen { panel.setPath(path, from: panel.container) } else { openComments(path) }
  }

  private func openComments(_ path: [CommentRoute] = [], notice: String? = nil) {
    panel.open(path, notice: notice)
    column?.claim(panel, route: route)
  }

  private var loadKey: LoadKey {
    LoadKey(pageID: pageID, version: pinnedVersion, attempt: attempt)
  }

  private var markKey: PassageMarkKey {
    PassageMarkKey(
      loaded: documentShown, generation: passages.generation, marks: comments?.passageMarks)
  }

  private func closeComments() {
    panel.close()
    commentLink = nil
    revealing = nil
    passageNotice = nil
  }

  private func openThread(_ id: String) {
    guard panel.mayOpen, !checking, !opener.resolving, let comments else { return }
    if id.hasPrefix(WaitingComment.markPrefix) {
      if let path = comments.path(markID: id) { openComments(path) }
      return
    }
    guard comments.thread(id) != nil else { return }
    openComments([.thread(id)])
  }

  private func commentOnSelection() {
    guard !capturing, panel.mayOpen, let model = comments, model.mayComment else { return }
    capturing = true
    let turn = panel.turn
    Task { @MainActor in
      let captured = await passages.capture()
      capturing = false
      guard comments === model, model.mayComment, panel.mayOpen, panel.turn == turn else { return }
      switch captured {
      case .passage(let selection):
        openComments([.passage(selection)])
      case .text(let quote):
        if model.composer(threadID: nil).receive(quote: quote) == .merged {
          openComments([.compose])
        } else {
          passageNotice = CommentText.documentBusy
        }
      case nil:
        passageNotice = CommentText.textUnreadable
      }
    }
  }

  private func openLinkedComment(_ model: ArtifactCommentsModel) async {
    guard let link = linkedComment, comments === model, !Task.isCancelled, model.phase != .loading else { return }
    let thread = link == .list || model.listing == nil ? nil : await model.thread(of: link)
    guard comments === model, linkedComment == link, !Task.isCancelled else { return }
    if let thread, model.thread(thread.id) == nil {
      let home = thread.pageID == nil || thread.pageID == "home"
      let page = pages.first { $0.id == thread.pageID || $0.id == thread.pageCanonicalID }?.id
      if home || page != nil, page != pageID {
        arrival?.version = nil
        arrival?.pageID = page
        pinnedVersion = nil
        pageID = page
        return
      }
    }
    linkedComment = nil
    guard panel.mayOpen, model.phase != .unavailable else { return }
    if let thread, model.thread(thread.id) != nil {
      openComments([.thread(thread.id)])
    } else {
      openComments(notice: link == .list || model.listing == nil ? nil : CommentText.linkUnresolved)
    }
  }

  private func stopPendingTaps() {
    tapToken += 1
    pageCheck?.cancel()
    pageCheck = nil
    checking = false
    opener.cancel()
  }

  private func showPage(_ id: String?, fragment: String?, version: Int?, link: URL, leave: @escaping LeaveReader) {
    stopPendingTaps()
    let token = tapToken
    let known = id == nil || pages.contains(where: { $0.id == id })
    if known, version == nil {
      switchTo(id, fragment: fragment, version: nil)
      return
    }
    guard let artifactID = info?.id else {
      leave(link)
      return
    }
    let revision = app.loginRevision
    checking = true
    pageCheck = Task { @MainActor in
      let outcome: Result<[ArtifactPageInfo]?, Error>
      var target = id
      do {
        var refreshed: [ArtifactPageInfo]?
        if let id, !known {
          let listed = try await api.artifactPages(id: artifactID)
          let page = try await LinkedPage.resolve(id, listed: listed.map(\.id)) {
            try await api.linkedPage(artifactID: artifactID, ref: id)
          }
          target = try ArtifactLink(ref: .id(artifactID), pageID: id).landing(on: page).pageID
          refreshed = listed
        }
        if let version {
          if let target {
            let versions = try await api.artifactPageVersions(id: artifactID, pageID: target)
            guard versions.contains(version) else { throw APIError.invalidResponse }
          } else {
            try await api.requireArtifactVersion(id: artifactID, number: version)
          }
        }
        outcome = .success(refreshed)
      } catch {
        outcome = .failure(error)
      }
      guard !Task.isCancelled, tapToken == token, app.loginRevision == revision, app.session != nil else { return }
      checking = false
      pageCheck = nil
      switch outcome {
      case .success(let refreshed):
        if let refreshed { pages = refreshed }
        switchTo(target, fragment: fragment, version: version)
      case .failure(APIError.unauthorized):
        app.expire(rejecting: api)
      case .failure:
        leave(link)
      }
    }
  }

  private func switchTo(_ id: String?, fragment: String?, version: Int?) {
    self.fragment = fragment
    pinnedVersion = version
    if pageID == id {
      attempt += 1
    } else {
      pageID = id
    }
  }

  private func land(_ target: ArtifactRoute) {
    stopPendingTaps()
    linkedComment = target.comment
    arrival = target
    switch LandingStep.of(target, pageID: pageID, hasComments: comments != nil) {
    case .stay: return
    case .show: switchTo(target.pageID, fragment: target.fragment, version: target.version)
    case .reload: attempt += 1
    case .comments:
      guard let comments else { return }
      Task {
        await panel.waitForSheet()
        await openLinkedComment(comments)
      }
    }
  }

  private func openArtifact(_ link: ArtifactLink, url: URL, leave: @escaping LeaveReader) {
    stopPendingTaps()
    guard let push else {
      leave(url)
      return
    }
    opener.open(url, app: app, push: push, openOutside: leave)
  }

  private func refused(status: Int, signIn: Bool) {
    webLoaded = false
    if signIn {
      failure = PhoneText.artifactSignInAgain
    } else if status == 401 || (status == 403 && info?.passwordActive == true) {
      protected = true
    } else {
      failure = ServerSignal.statuses.contains(status) ? ServerText.readerAway : PhoneText.artifactFailed
    }
  }

  private func commentsButton(_ comments: ArtifactCommentsModel) -> some View {
    let open = comments.listing?.openCount ?? 0
    return Button {
      openComments()
    } label: {
      Image(
        systemName: comments.waiting.isEmpty ? (open > 0 ? "text.bubble.fill" : "text.bubble") : "ellipsis.bubble.fill"
      )
      .accessibilityLabel(CommentText.buttonLabel(comments.listing?.openCount, waiting: comments.waiting.count))
    }
    .accessibilityFocused($commentsFocused)
  }

  private func sheetClosed() {
    panel.sheetDismissed()
    openCommentLink()
    guard let id = revealing else { return }
    revealing = nil
    reveal(id)
  }

  private func reveal(_ id: String) {
    guard let model = comments, let thread = model.thread(id), model.mayPlace(thread) else { return }
    Task { @MainActor in
      let shown = await passages.reveal(id, anchor: thread.anchor)
      guard comments === model, !shown else { return }
      switch passages.places[id] {
      case .ambiguous: passageNotice = CommentText.severalInText
      case .missing: passageNotice = CommentText.notInText
      case .found, nil: passageNotice = CommentText.notVisible
      }
    }
  }

  private func openCommentLink() {
    guard let url = commentLink else { return }
    commentLink = nil
    if let push {
      opener.open(url, app: app, push: push)
    } else {
      HandOffs.shared.open(url)
    }
  }

  private func offerComments(_ info: ArtifactInfo, page: ArtifactPageInfo?, version: Int) {
    offerComments(
      CommentTarget(
        artifactID: info.id, artifactTitle: info.title, pageID: page?.id, pageTitle: page?.title ?? PhoneText.homePage,
        version: version), backend: api)
  }

  private func offerComments(
    _ target: CommentTarget, backend: any CommentsBackend,
    readSaved: (@MainActor () async -> OfflineCommentPage?)? = nil
  ) {
    comments = commentsModel(target, backend: backend, readSaved: readSaved, marksShownVersion: readSaved != nil)
  }

  private func commentsModel(
    _ target: CommentTarget, backend: any CommentsBackend,
    readSaved: (@MainActor () async -> OfflineCommentPage?)? = nil, marksShownVersion: Bool = false
  ) -> ArtifactCommentsModel {
    let model = ArtifactCommentsModel(
      target: target, backend: backend, drafts: app.commentDrafts(for: api), readSaved: readSaved,
      marksShownVersion: marksShownVersion, onUnauthorized: { [app, api] in app.expire(rejecting: api) })
    model.disconnected = pathLost && commentsDisconnected
    model.wasPosted = { [outbox = app.outbox] in outbox.sent.contains($0) }
    model.onPosted = { [weak model, weak panel, passages] anchor in
      guard let model, panel?.model === model else { return }
      Task { await passages.deselect(anchor) }
    }
    model.onSent = { [weak model, weak panel] anchor in
      guard let model, panel?.model === model else { return }
      panel?.sent(anchor)
      UIAccessibility.post(notification: .announcement, argument: CommentText.posted)
    }
    return model
  }

  private var contentsMenu: some View {
    Menu {
      Picker(
        PhoneText.contents,
        selection: Binding(
          get: { pageID },
          set: { selected in
            stopPendingTaps()
            pinnedVersion = nil
            fragment = nil
            pageID = selected
          })
      ) {
        if savedContent?.manifest.shows(pageID: nil) ?? true {
          Text(PhoneText.homePage).tag(String?.none)
        }
        ForEach(shownPages) { page in
          Text(page.title).tag(Optional(page.id))
        }
      }
    } label: {
      Image(systemName: "list.bullet")
        .accessibilityLabel(PhoneText.contents)
    }
  }

  private var openedLink: URL? { arrival?.openedLink(pageID: pageID, version: pinnedVersion) }

  private var agnesContext: AgnesContext? {
    let facts = savedCopy?.manifest.facts ?? savedContent?.manifest.facts
    let link = currentReaderLink ?? facts.flatMap { AgnesContext.savedLink(readerURL: $0.readerURL, shareID: $0.shareID) }
    return link.map { AgnesContext(title: info?.title ?? facts?.title ?? route.title, link: $0) }
  }

  private var currentReaderLink: URL? {
    let raw = pageID.flatMap { id in pages.first { $0.id == id }?.readerURL } ?? info?.readerURL
    guard let raw, let url = URL(string: raw), url.scheme?.lowercased() == "https" else { return nil }
    return ArtifactReading.pinned(url, version: pinnedVersion)
  }

  private func load(_ running: Int) async -> Bool {
    let finished = await loadOnline(running)
    if !Task.isCancelled, failure != nil || (showsIndex && !offline.showsSaved) { _ = offline.answered(running) }
    return finished
  }

  private func loadOnline(_ running: Int) async -> Bool {
    failure = nil
    protected = false
    webLoaded = false
    offline.forgetOnline()
    shown = nil
    panel.documentReplaced()
    commentLink = nil
    revealing = nil
    passageNotice = nil
    passages.documentChanged()
    let fragment = self.fragment
    do {
      if info == nil {
        let ask = offlineOrigin.flatMap { app.offline.ask($0) }
        async let detail = api.artifact(id: route.id)
        async let listed = pagesOrEmpty()
        async let mode = spaceHome()
        let found = try await detail
        if found.id == route.id { await app.offline.heard(found.offlineCopies, ask) }
        guard opening.isWaiting(running) else { return offline.showsSaved }
        info = found
        app.noteReaderURL(info?.readerURL, from: api)
        pages = await listed
        switch await mode {
        case .success(let home):
          homeIsIndex = home?.homeMode == "index"
          homeRead = true
        case .failure: break
        }
      }
      guard opening.isWaiting(running) else { return offline.showsSaved }
      guard let info else { return false }
      if homeIsIndex, pageID == nil, pinnedVersion == nil {
        if linkedComment != nil || waitingComment != nil, let version = info.headVersion { offerComments(info, page: nil, version: version) }
        return true
      }
      if let pageID, !pages.contains(where: { $0.id == pageID }) {
        let refreshed = try await api.artifactPages(id: route.id)
        guard !Task.isCancelled, self.pageID == pageID else { return false }
        guard opening.isWaiting(running) else { return offline.showsSaved }
        pages = refreshed
        guard pages.contains(where: { $0.id == pageID }) else {
          failure = PhoneText.artifactPageMissing
          return false
        }
      }
      guard let readerURL = info.readerURL, ArtifactReading.readerHost(readerURL) != nil else {
        failure = PhoneText.artifactNoReader
        return false
      }
      let page = pageID.flatMap { id in pages.first { $0.id == id } }
      guard let version = pinnedVersion ?? (page == nil ? info.headVersion : page?.headVersion) else {
        failure = PhoneText.artifactNoVersion
        return false
      }
      offerComments(info, page: page, version: version)
      let code = try await api.embedCode(artifactID: info.id, version: version, pageID: page?.id)
      guard opening.isWaiting(running) else { return offline.showsSaved }
      guard !Task.isCancelled else { return false }
      guard
        let url = ArtifactReading.embedURL(
          readerURL: readerURL, version: version, pageID: page?.id, code: code, fragment: fragment)
      else {
        failure = PhoneText.artifactFailed
        return false
      }
      offline.ask(url, attempt: running)
      return true
    } catch APIError.unauthorized {
      app.expire(rejecting: api)
      return false
    } catch {
      guard opening.isWaiting(running) else { return lateFailure(running, error) }
      guard !Task.isCancelled else { return false }
      if offline.failed(running, error) { return true }
      if OfflineFailure.of(error) == .unavailable, let savedCopy, !savedCopy.manifest.shows(pageID: pageID) {
        failure = OfflineText.pageNotSaved
        return false
      }
      if let away = error as? APIError, away.isServerAway {
        failure = away.userMessage
        return false
      }
      let message = (error as? APIError)?.userMessage
      failure = message.map { "\(PhoneText.artifactFailed) \($0)" } ?? PhoneText.artifactFailed
      return false
    }
  }

  private func lateFailure(_ running: Int, _ error: Error) -> Bool {
    _ = offline.failed(running, error)
    return offline.showsSaved
  }

  private func spaceHome() async -> Result<SpaceIndexPage?, Error> {
    do {
      return .success(try await api.spaceHome(id: route.id))
    } catch {
      return .failure(error)
    }
  }

  private func pagesOrEmpty() async -> [ArtifactPageInfo] {
    (try? await api.artifactPages(id: route.id)) ?? []
  }
}

struct PageChoice: Identifiable, Equatable {
  let id: String
  let title: String
}

private struct SavedDocumentKey: Hashable {
  let copyID: String
  let pageID: String?
}

private struct SavedReading: Equatable {
  let content: ObjectIdentifier
  let reachable: Bool
  let answered: Bool
  let active: Bool
}

private struct LoadKey: Equatable {
  let pageID: String?
  let version: Int?
  let attempt: Int
}

struct ReaderSkeleton: View {
  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      Capsule().fill(Paper.surfaceSunken).frame(width: 220, height: 20)
      ForEach(0..<7, id: \.self) { index in
        Capsule().fill(Paper.surfaceSunken).frame(height: 11)
          .frame(maxWidth: index % 3 == 2 ? 200 : .infinity, alignment: .leading)
      }
      Spacer()
    }
    .padding(20)
    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    .background(Paper.surface)
    .accessibilityHidden(true)
  }
}

typealias LeaveReader = @MainActor (URL) -> Void

struct ReaderWebView: UIViewRepresentable {
  let url: URL
  let policy: ReaderPolicy
  let attempt: Int
  let onFinish: (Int) -> Void
  let onFail: (Int) -> Void
  let onAnswer: (Int, Int, Bool) -> Bool
  let onPage: (String?, String?, Int?, URL, @escaping LeaveReader) -> Void
  let onArtifact: (ArtifactLink, URL, @escaping LeaveReader) -> Void
  var routesInApp: (URL) -> ArtifactLink? = { _ in nil }
  let passages: PassageReader
  let mayComment: Bool
  let onPassage: (String) -> Void
  let onCommentSelection: () -> Void

  func makeCoordinator() -> Coordinator {
    Coordinator(
      passages: passages, onPassage: onPassage,
      policy: policy, onFinish: onFinish, onFail: onFail, onAnswer: onAnswer, onPage: onPage,
      onArtifact: onArtifact, routesInApp: routesInApp)
  }

  func makeUIView(context: Context) -> WKWebView {
    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .nonPersistent()
    let script = context.coordinator.script
    script.install(in: configuration)
    let view = ReaderPageView(frame: .zero, configuration: configuration)
    script.attach(view)
    script.onSelection = { [weak passages, weak script] in
      guard let passages, let script else { return }
      Task { await passages.selectionChanged(from: script) }
    }
    passages.attach(script)
    view.offersComment = { [weak passages] in passages?.hasSelection == true }
    view.navigationDelegate = context.coordinator
    context.coordinator.view = view
    view.allowsLinkPreview = false
    view.isOpaque = false
    view.backgroundColor = .clear
    let touches = ReaderTouchRecognizer()
    touches.onTouch = { [weak coordinator = context.coordinator, weak view] outcome, touch in
      guard let view, let point = TouchedLink.pagePoint(touch, in: view) else { return }
      coordinator?.touched(outcome, at: point)
    }
    view.addGestureRecognizer(touches)
    return view
  }

  func updateUIView(_ view: WKWebView, context: Context) {
    context.coordinator.policy = policy
    context.coordinator.onFinish = onFinish
    context.coordinator.onFail = onFail
    context.coordinator.onAnswer = onAnswer
    context.coordinator.onPage = onPage
    context.coordinator.onArtifact = onArtifact
    context.coordinator.routesInApp = routesInApp
    context.coordinator.onPassage = onPassage
    (view as? ReaderPageView)?.onComment = mayComment ? onCommentSelection : nil
    guard context.coordinator.loaded != url else { return }
    context.coordinator.loaded = url
    context.coordinator.attempt = attempt
    context.coordinator.refusing = false
    context.coordinator.gate.reset()
    view.load(URLRequest(url: url))
  }

  static func dismantleUIView(_ view: WKWebView, coordinator: Coordinator) {
    view.stopLoading()
    view.navigationDelegate = nil
    coordinator.script.remove(from: view)
  }

  @MainActor
  final class Coordinator: NSObject, WKNavigationDelegate {
    var policy: ReaderPolicy
    var onFinish: (Int) -> Void
    var onFail: (Int) -> Void
    var onAnswer: (Int, Int, Bool) -> Bool
    var attempt = 0
    var onPage: (String?, String?, Int?, URL, @escaping LeaveReader) -> Void
    var onArtifact: (ArtifactLink, URL, @escaping LeaveReader) -> Void
    var routesInApp: (URL) -> ArtifactLink?
    var loaded: URL?
    var refusing = false
    var gate = ReaderLinkGate()
    weak var view: WKWebView?
    let script = WebPassageScript()
    private let passages: PassageReader
    var onPassage: (String) -> Void
    private var taps = 0

    init(
      passages: PassageReader, onPassage: @escaping (String) -> Void,
      policy: ReaderPolicy, onFinish: @escaping (Int) -> Void,
      onFail: @escaping (Int) -> Void, onAnswer: @escaping (Int, Int, Bool) -> Bool, onPage: @escaping (String?, String?, Int?, URL, @escaping LeaveReader) -> Void,
      onArtifact: @escaping (ArtifactLink, URL, @escaping LeaveReader) -> Void, routesInApp: @escaping (URL) -> ArtifactLink?
    ) {
      self.passages = passages
      self.onPassage = onPassage
      self.policy = policy
      self.onFinish = onFinish
      self.onFail = onFail
      self.onAnswer = onAnswer
      self.onPage = onPage
      self.onArtifact = onArtifact
      self.routesInApp = routesInApp
    }

    func webView(
      _ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse
    ) async -> WKNavigationResponsePolicy {
      guard navigationResponse.isForMainFrame, let http = navigationResponse.response as? HTTPURLResponse,
        http.url?.path == loaded?.path
      else { return .allow }
      if onAnswer(attempt, http.statusCode, http.value(forHTTPHeaderField: "WWW-Authenticate") != nil) { return .allow }
      refusing = true
      return .cancel
    }

    func webView(
      _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction
    ) async -> WKNavigationActionPolicy {
      guard let url = navigationAction.request.url else { return .cancel }
      let verdict = gate.decide(
        url: url,
        mainFrame: navigationAction.targetFrame?.isMainFrame ?? true,
        linkActivated: navigationAction.navigationType == .linkActivated,
        assistive: ReaderAssistance.active,
        policy: policy,
        routesInApp: { routesInApp($0) != nil })
      if case .proceed(.allow) = verdict { return .allow }
      carryOut(verdict, url: url, in: webView)
      return .cancel
    }

    private func carryOut(_ verdict: ReaderVerdict, url: URL, in webView: WKWebView) {
      switch verdict {
      case .proceed(let navigation):
        perform(navigation, url: url)
      case .confirm(let navigation):
        confirm(url, in: webView) { $0.perform(navigation, url: url) }
      case .check(let navigation, let point):
        let document = loaded
        Task { [weak self, weak webView] in
          guard let webView else { return }
          let touched = await TouchedLink.href(at: point, in: webView)
          guard let self, self.loaded == document, webView.navigationDelegate === self else { return }
          let matches = ReaderLinkGate.matches(touched, destination: url)
          self.carryOut(self.gate.resolve(navigation, matchesTouchedLink: matches), url: url, in: webView)
        }
      }
    }

    func touched(_ outcome: ReaderTouchTracker.Outcome, at point: CGPoint) {
      taps += 1
      switch outcome {
      case .tap:
        gate.tapped(at: point)
        openPassage(at: point)
      case .hold: gate.held()
      case .none: break
      }
    }

    private func openPassage(at point: CGPoint) {
      guard !passages.hasSelection else { return }
      let tap = taps
      let generation = passages.generation
      let document = loaded
      Task { [weak self] in
        try? await Task.sleep(for: PassageTap.settle)
        guard let self, self.isCurrent(tap, generation, document),
          let id = await self.passages.thread(at: point), self.isCurrent(tap, generation, document)
        else { return }
        self.onPassage(id)
      }
    }

    private func isCurrent(_ tap: Int, _ generation: Int, _ document: URL?) -> Bool {
      tap == taps && generation == passages.generation && document == loaded && !gate.confirming
        && view?.navigationDelegate === self
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
      taps += 1
      passages.documentChanged()
    }

    private func perform(_ navigation: ReaderNavigation, url: URL) {
      switch navigation {
      case .allow, .cancel:
        break
      case .showPage(let id, let fragment, let version):
        onPage(id, fragment, version, url, leave)
      case .openArtifact(let link):
        onArtifact(link, url, leave)
      case .openOutside(let target):
        if let link = routesInApp(target) {
          onArtifact(link, target, leave)
        } else {
          HandOffs.shared.open(target)
        }
      }
    }

    private var leave: LeaveReader {
      { [weak self, document = loaded] url in
        guard let self, let view = self.view, view.navigationDelegate === self, self.loaded == document,
          case .confirm = self.gate.resolve(.openOutside(url), matchesTouchedLink: false)
        else { return }
        self.confirm(url, in: view) { _ in HandOffs.shared.open(url) }
      }
    }

    private func confirm(_ url: URL, in webView: WKWebView, then proceed: @escaping @MainActor (Coordinator) -> Void) {
      let alert = UIAlertController(
        title: PhoneText.openDestination(ArtifactReading.destination(url)), message: nil, preferredStyle: .alert)
      alert.addAction(
        UIAlertAction(title: PhoneText.cancel, style: .cancel) { [weak self] _ in
          self?.gate.confirmationEnded(declined: true)
        })
      alert.addAction(
        UIAlertAction(title: PhoneText.open, style: .default) { [weak self] _ in
          guard let self else { return }
          self.gate.confirmationEnded(declined: false)
          proceed(self)
        })
      var presenter = webView.window?.rootViewController
      while let presented = presenter?.presentedViewController, !presented.isBeingDismissed { presenter = presented }
      presenter?.present(alert, animated: true)
      if alert.presentingViewController == nil { gate.confirmationEnded(declined: false) }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
      onFinish(attempt)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
      if !refusing, (error as NSError).code != NSURLErrorCancelled { onFail(attempt) }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
      if !refusing, (error as NSError).code != NSURLErrorCancelled { onFail(attempt) }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
      onFail(attempt)
    }
  }
}

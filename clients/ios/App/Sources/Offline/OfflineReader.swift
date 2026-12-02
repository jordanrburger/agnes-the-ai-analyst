import AgnesCore
import Network
import Observation
import UIKit
import WebKit

enum OfflineScheme {
  static let name = "agnes-saved"

  static func origin(_ copyID: String) -> String { "\(name)://\(copyID)" }

  static func url(_ content: OfflineContent, fragment: String? = nil) -> URL? {
    let base = origin(content.manifest.copyID) + content.document.html.path
    guard let fragment, !fragment.isEmpty, !fragment.contains("#") else { return URL(string: base) }
    return URL(string: base + "#" + fragment) ?? URL(string: base)
  }

  static func policy(_ content: OfflineContent) -> String {
    let origin = origin(content.manifest.copyID)
    let assets = "\(origin)/p/\(content.manifest.facts.shareID)/assets/"
    return
      "sandbox allow-scripts; default-src 'none'; script-src \(origin) 'unsafe-inline'; "
      + "style-src \(origin) 'unsafe-inline'; img-src data: blob: \(assets); font-src data: \(origin); "
      + "media-src 'none'; connect-src 'none'; worker-src 'none'; frame-src 'none'; object-src 'none'; "
      + "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
  }

  static func preflight(_ content: OfflineContent) -> URL? {
    URL(string: origin(content.manifest.copyID) + preflightPath)
  }

  static let preflightPath = "/agnes-preflight"

  static func withoutFragment(_ url: URL) -> String {
    url.absoluteString.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false).first.map(String.init) ?? ""
  }
}

enum OfflineAnswer: Equatable {
  case preflight
  case document(OfflineEntry)
  case resource(OfflineEntry)
  case missing
  case refused

  static func of(_ request: URLRequest, content: OfflineContent) -> OfflineAnswer {
    guard let url = request.url, let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
      components.scheme == OfflineScheme.name, components.percentEncodedHost == content.manifest.copyID,
      components.port == nil, components.percentEncodedUser == nil, components.percentEncodedPassword == nil,
      (request.httpMethod ?? "GET") == "GET"
    else { return .refused }
    let path = components.percentEncodedPath
    if path == OfflineScheme.preflightPath {
      return components.percentEncodedQuery == nil && request.mainDocumentURL == url ? .preflight : .refused
    }
    if path == content.document.html.path {
      let main = request.mainDocumentURL.map(OfflineScheme.withoutFragment)
      return components.percentEncodedQuery == nil && main == OfflineScheme.withoutFragment(url)
        ? .document(content.document.html) : .refused
    }
    guard let entry = content.document.resources.first(where: { $0.path == path }) else { return .missing }
    if !path.hasPrefix("/_static/"), components.percentEncodedQuery != nil { return .missing }
    return .resource(entry)
  }
}

@MainActor
final class OfflineSchemeHandler: NSObject, WKURLSchemeHandler {
  static let reads = 2
  static let waiting = 300
  static let budget = 600 * 1024 * 1024

  private struct Job {
    let id: ObjectIdentifier
    let task: any WKURLSchemeTask
    let entry: OfflineEntry
    let answer: OfflineAnswer
  }

  private let content: OfflineContent
  private let read: @Sendable (OfflineContent, OfflineEntry) -> Data?
  private var queue: [Job] = []
  private var running: [String: [Job]] = [:]
  private var delivered = 0
  private var closed = false
  private(set) var misses: Set<String> = []
  private(set) var requests = 0

  var reading: Int { running.count }

  var outstanding: Int { queue.count + running.values.reduce(0) { $0 + $1.count } }

  init(
    content: OfflineContent, read: @escaping @Sendable (OfflineContent, OfflineEntry) -> Data? = { $0.data($1) }
  ) {
    self.content = content
    self.read = read
  }

  func close() {
    closed = true
    let jobs = queue + running.values.joined()
    queue = []
    running = [:]
    for job in jobs { job.task.didFailWithError(URLError(.cancelled)) }
  }

  func webView(_ webView: WKWebView, start task: any WKURLSchemeTask) {
    requests += 1
    guard !closed, content.isOpen else {
      task.didFailWithError(URLError(.cancelled))
      return
    }
    let answer = OfflineAnswer.of(task.request, content: content)
    switch answer {
    case .refused:
      task.didFailWithError(URLError(.noPermissionsToReadFile))
    case .missing:
      misses.insert(task.request.url?.path ?? "")
      task.didFailWithError(URLError(.resourceUnavailable))
    case .preflight:
      deliver(Data("<!doctype html><title></title>".utf8), type: "text/html", answer: answer, to: task)
    case .document(let entry), .resource(let entry):
      guard outstanding < Self.waiting else {
        misses.insert(entry.path)
        task.didFailWithError(URLError(.resourceUnavailable))
        return
      }
      queue.append(Job(id: ObjectIdentifier(task), task: task, entry: entry, answer: answer))
      pump()
    }
  }

  func webView(_ webView: WKWebView, stop task: any WKURLSchemeTask) {
    let id = ObjectIdentifier(task)
    queue.removeAll { $0.id == id }
    for key in running.keys { running[key]?.removeAll { $0.id == id } }
  }

  private func pump() {
    var held: [Job] = []
    while !queue.isEmpty {
      let job = queue.removeFirst()
      if running[job.entry.sha256] != nil {
        running[job.entry.sha256]?.append(job)
      } else if running.count < Self.reads {
        begin(job)
      } else {
        held.append(job)
      }
    }
    queue = held
  }

  private func begin(_ job: Job) {
    let sha256 = job.entry.sha256
    running[sha256] = [job]
    let content = content
    let read = read
    Task { [weak self] in
      let data = await Task.detached { read(content, job.entry) }.value
      self?.finish(sha256, data: data)
    }
  }

  private func finish(_ sha256: String, data: Data?) {
    let jobs = running.removeValue(forKey: sha256) ?? []
    for job in jobs where !closed {
      guard let data, content.isOpen, delivered + data.count <= Self.budget else {
        misses.insert(job.entry.path)
        job.task.didFailWithError(URLError(.resourceUnavailable))
        continue
      }
      delivered += data.count
      deliver(data, type: job.entry.type, answer: job.answer, to: job.task)
    }
    if !closed { pump() }
  }

  private func deliver(_ data: Data, type: String, answer: OfflineAnswer, to task: any WKURLSchemeTask) {
    guard let response = response(task.request, type: type, answer: answer, size: data.count) else {
      task.didFailWithError(URLError(.resourceUnavailable))
      return
    }
    task.didReceive(response)
    task.didReceive(data)
    task.didFinish()
  }

  private func response(_ request: URLRequest, type: String, answer: OfflineAnswer, size: Int) -> HTTPURLResponse? {
    guard let url = request.url else { return nil }
    var headers = [
      "Content-Length": "\(size)", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
      "Cache-Control": "no-store", "X-DNS-Prefetch-Control": "off",
    ]
    if case .resource = answer {
      headers["Content-Type"] = type.hasPrefix("text/") || type.hasSuffix("javascript") ? "\(type); charset=utf-8" : type
      headers["Access-Control-Allow-Origin"] = "*"
    } else {
      headers["Content-Type"] = "text/html; charset=utf-8"
      headers["Content-Security-Policy"] = OfflineScheme.policy(content)
      headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), display-capture=()"
    }
    return HTTPURLResponse(url: url, statusCode: 200, httpVersion: "HTTP/1.1", headerFields: headers)
  }
}

enum OfflineLockdownError: Error, Equatable {
  case rules
  case proxy
}

@MainActor
struct OfflineLockdown {
  var compile: () async throws -> WKContentRuleList?
  var proxies: (WKWebsiteDataStore, [ProxyConfiguration]) -> Void

  static let system = OfflineLockdown(
    compile: {
      try await WKContentRuleListStore.default().compileContentRuleList(
        forIdentifier: "agnes-offline-reader", encodedContentRuleList: rules)
    },
    proxies: { $0.proxyConfigurations = $1 })

  static let rules = """
    [{"trigger":{"url-filter":".*"},"action":{"type":"block"}},
    {"trigger":{"url-filter":"^agnes-saved://"},"action":{"type":"ignore-previous-rules"}},
    {"trigger":{"url-filter":"^data:"},"action":{"type":"ignore-previous-rules"}},
    {"trigger":{"url-filter":"^blob:"},"action":{"type":"ignore-previous-rules"}}]
    """

  static let removals = """
    for (const name of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel', 'RTCRtpSender',
      'RTCIceCandidate', 'RTCSessionDescription', 'WebTransport']) {
      try {
        Object.defineProperty(window, name, { value: undefined, writable: false, configurable: false });
      } catch (error) {}
    }
    """

  static let mediaWorld = WKContentWorld.world(name: "agnes-offline-media")

  static func mediaNote(_ text: String) -> String {
    """
    const note = '\(text)';
    const noted = new WeakSet();
    const replace = (media) => {
      if (noted.has(media)) return;
      noted.add(media);
      const box = document.createElement('div');
      box.setAttribute('role', 'img');
      box.setAttribute('aria-label', note);
      box.textContent = note;
      box.style.cssText = 'display:inline-block;padding:12px;border:1px solid currentColor;border-radius:8px;opacity:.7';
      media.style.setProperty('display', 'none', 'important');
      media.after(box);
    };
    const sweep = (node) => {
      if (!(node instanceof Element)) return;
      if (node.matches('video, audio')) return replace(node);
      for (const media of node.querySelectorAll('video, audio')) replace(media);
    };
    new MutationObserver((changes) => {
      for (const change of changes) for (const node of change.addedNodes) sweep(node);
    }).observe(document, { childList: true, subtree: true });
    sweep(document.documentElement);
    """
  }

  static let preflight = """
    return [self.origin, typeof RTCPeerConnection, typeof webkitRTCPeerConnection, typeof RTCDataChannel,
      typeof WebTransport, typeof (window.webkit && window.webkit.messageHandlers)];
    """

  static let preflightAnswer = ["null", "undefined", "undefined", "undefined", "undefined", "undefined"]

  func useProxy(_ store: WKWebsiteDataStore) throws {
    var dead = ProxyConfiguration(socksv5Proxy: .hostPort(host: "127.0.0.1", port: 9))
    dead.allowFailover = false
    proxies(store, [dead])
    guard store.proxyConfigurations.count == 1, store.proxyConfigurations.allSatisfy({ !$0.allowFailover }) else {
      throw OfflineLockdownError.proxy
    }
  }

  func useRules(_ controller: WKUserContentController) async throws {
    guard let rules = try? await compile() else { throw OfflineLockdownError.rules }
    controller.add(rules)
  }

  func configuration(
    handler: OfflineSchemeHandler, mediaText: String, marks: WebPassageScript? = nil
  ) async throws -> WKWebViewConfiguration {
    let configuration = WKWebViewConfiguration()
    let store = WKWebsiteDataStore.nonPersistent()
    try useProxy(store)
    configuration.websiteDataStore = store
    try await useRules(configuration.userContentController)
    configuration.userContentController.addUserScript(
      WKUserScript(source: Self.removals, injectionTime: .atDocumentStart, forMainFrameOnly: false, in: .page))
    configuration.userContentController.addUserScript(
      WKUserScript(
        source: Self.mediaNote(mediaText), injectionTime: .atDocumentStart, forMainFrameOnly: true, in: Self.mediaWorld))
    marks?.install(in: configuration)
    configuration.setURLSchemeHandler(handler, forURLScheme: OfflineScheme.name)
    configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
    configuration.preferences.isFraudulentWebsiteWarningEnabled = false
    configuration.mediaTypesRequiringUserActionForPlayback = .all
    configuration.allowsAirPlayForMediaPlayback = false
    configuration.allowsPictureInPictureMediaPlayback = false
    configuration.dataDetectorTypes = []
    return configuration
  }
}

enum OfflineNavigation: Equatable {
  case allow
  case cancel
  case consider(URL)

  static func decide(
    _ url: URL, mainFrame: Bool?, linkActivated: Bool, download: Bool, document: URL, preflight: URL? = nil
  ) -> OfflineNavigation {
    guard !download else { return .cancel }
    if let preflight { return mainFrame == true && url == preflight ? .allow : .cancel }
    if mainFrame == true, OfflineScheme.withoutFragment(url) == OfflineScheme.withoutFragment(document) { return .allow }
    if mainFrame == false, url.scheme?.lowercased() == "about" { return .allow }
    return linkActivated ? .consider(url) : .cancel
  }

  static func allowsResponse(_ response: URLResponse, mainFrame: Bool, document: URL) -> Bool {
    guard let url = response.url else { return false }
    guard mainFrame else { return url.scheme?.lowercased() == "about" }
    return OfflineScheme.withoutFragment(url) == OfflineScheme.withoutFragment(document)
      && response.mimeType == "text/html"
  }
}

enum OfflineLink: Equatable {
  case page(String?, fragment: String?, version: Int?)
  case artifact(ArtifactLink)
  case outside(URL)
  case notSaved

  static func readerURL(_ url: URL, manifest: OfflineManifest) -> URL? {
    guard url.scheme?.lowercased() == OfflineScheme.name else { return url }
    guard url.host?.lowercased() == manifest.copyID,
      let saved = URLComponents(url: url, resolvingAgainstBaseURL: false),
      var reader = URLComponents(string: manifest.readerOrigin)
    else { return nil }
    reader.percentEncodedPath = saved.percentEncodedPath
    reader.percentEncodedQuery = saved.percentEncodedQuery
    reader.percentEncodedFragment = saved.percentEncodedFragment
    return reader.url
  }

  static func of(_ navigation: ReaderNavigation, manifest: OfflineManifest) -> OfflineLink? {
    switch navigation {
    case .allow, .cancel:
      return nil
    case .showPage(let pageID, let fragment, let version):
      if manifest.opensList(pageID, version: version) { return .page(nil, fragment: nil, version: nil) }
      guard let document = manifest.document(ref: pageID), version == nil || version == document.version else {
        return .notSaved
      }
      return .page(document.pageID, fragment: fragment, version: version)
    case .openArtifact(let link):
      return .artifact(link)
    case .openOutside(let url):
      if let reader = URL(string: manifest.readerOrigin), RedirectGuard.sameOrigin(url, reader) { return .notSaved }
      return .outside(url)
    }
  }
}

struct OfflineLinkGate {
  static let rest: TimeInterval = 2

  private let now: () -> TimeInterval
  private var touchedAt: TimeInterval?
  private var heldAt: TimeInterval?
  private var cancelledAt: TimeInterval?
  private(set) var asking = false

  init(now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
    self.now = now
  }

  mutating func tapped() {
    touchedAt = now()
    heldAt = nil
  }

  mutating func held() {
    heldAt = now()
    touchedAt = nil
  }

  mutating func ask(assistive: Bool) -> Bool {
    let touched = Self.isRecent(touchedAt, within: ReaderLinkGate.touchLifetime, now: now())
    let fromMenu = Self.isRecent(heldAt, within: ReaderLinkGate.menuLifetime, now: now())
    touchedAt = nil
    heldAt = nil
    guard touched || fromMenu || assistive, !asking, !Self.isRecent(cancelledAt, within: Self.rest, now: now()) else {
      return false
    }
    asking = true
    return true
  }

  mutating func answered(opens: Bool) {
    asking = false
    if !opens { cancelledAt = now() }
  }

  private static func isRecent(_ stamp: TimeInterval?, within lifetime: TimeInterval, now: TimeInterval) -> Bool {
    stamp.map { (0..<lifetime).contains(now - $0) } ?? false
  }
}

@MainActor
@Observable
final class OfflineReader: NSObject, WKNavigationDelegate, WKUIDelegate {
  enum Phase: Equatable {
    case preparing
    case loading
    case shown
    case unsafe
    case failed
    case closed
  }

  static let preflightLimit: Duration = .seconds(10)

  private(set) var phase: Phase = .preparing
  private(set) var webView: WKWebView?
  @ObservationIgnored private(set) var handler: OfflineSchemeHandler?
  @ObservationIgnored private var content: OfflineContent?
  @ObservationIgnored private var document: URL?
  @ObservationIgnored private var preflight: URL?
  @ObservationIgnored private var preflightDone: CheckedContinuation<Bool, Never>?
  @ObservationIgnored private var committed = false
  @ObservationIgnored private var gate = OfflineLinkGate()
  @ObservationIgnored private let lockdown: OfflineLockdown
  @ObservationIgnored private let loadLimit: Duration
  @ObservationIgnored private let assistive: () -> Bool
  @ObservationIgnored private let ask: (@MainActor (URL, @escaping @MainActor (Bool) -> Void) -> Void)?
  @ObservationIgnored private var started = false
  @ObservationIgnored var instance: URL?
  @ObservationIgnored var onLink: (OfflineLink) -> Void = { _ in }
  @ObservationIgnored var passages: PassageReader?
  @ObservationIgnored var onPassage: (String) -> Void = { _ in }
  @ObservationIgnored var onCommentSelection: (() -> Void)? {
    didSet { (webView as? ReaderPageView)?.onComment = onCommentSelection }
  }
  @ObservationIgnored private var marks: WebPassageScript?
  @ObservationIgnored private var taps = 0

  init(
    lockdown: OfflineLockdown? = nil, loadLimit: Duration = .seconds(15), assistive: (() -> Bool)? = nil,
    ask: (@MainActor (URL, @escaping @MainActor (Bool) -> Void) -> Void)? = nil
  ) {
    self.assistive = assistive ?? { ReaderAssistance.active }
    self.ask = ask
    self.lockdown = lockdown ?? .system
    self.loadLimit = loadLimit
  }

  private var isLive: Bool { phase != .closed && phase != .unsafe && content?.isOpen == true }

  func open(_ content: OfflineContent, fragment: String?) async {
    guard !started, phase == .preparing, !Task.isCancelled else { return }
    started = true
    self.content = content
    let handler = OfflineSchemeHandler(content: content)
    self.handler = handler
    guard let url = OfflineScheme.url(content, fragment: fragment), let blank = OfflineScheme.preflight(content) else {
      end(.failed)
      return
    }
    let marks = passages.map { _ in WebPassageScript() }
    let configuration: WKWebViewConfiguration
    do {
      configuration = try await lockdown.configuration(
        handler: handler, mediaText: OfflineText.mediaNotSaved, marks: marks)
    } catch {
      if isLive { end(.unsafe) }
      return
    }
    guard isLive, !Task.isCancelled else {
      close()
      return
    }
    document = url
    preflight = blank
    let view = makeView(configuration)
    attach(marks, to: view)
    webView = view
    view.load(URLRequest(url: blank))
    let finished = await finishesPreflight()
    guard isLive, !Task.isCancelled else {
      close()
      return
    }
    guard finished else {
      end(.failed)
      return
    }
    let answer = try? await view.callAsyncJavaScript(
      OfflineLockdown.preflight, arguments: [:], in: nil, contentWorld: .page)
    guard isLive, !Task.isCancelled, webView === view else {
      close()
      return
    }
    guard answer as? [String] == OfflineLockdown.preflightAnswer else {
      end(.unsafe)
      return
    }
    preflight = nil
    phase = .loading
    view.load(URLRequest(url: url))
    Task { [weak self, weak view, loadLimit] in
      try? await Task.sleep(for: loadLimit)
      guard let self, let view, self.isLive, self.webView === view, self.phase == .loading else { return }
      if self.committed { self.phase = .shown } else { self.end(.failed) }
    }
  }

  private func attach(_ marks: WebPassageScript?, to view: ReaderPageView) {
    guard let marks, let passages else { return }
    self.marks = marks
    marks.attach(view)
    marks.onSelection = { [weak passages, weak marks] in
      guard let passages, let marks else { return }
      Task { await passages.selectionChanged(from: marks) }
    }
    passages.attach(marks)
    view.offersComment = { [weak passages] in passages?.hasSelection == true }
    view.onComment = onCommentSelection
  }

  private func openPassage(at point: CGPoint) {
    guard let passages, !passages.hasSelection, phase == .shown else { return }
    let tap = taps
    let generation = passages.generation
    Task { [weak self] in
      try? await Task.sleep(for: PassageTap.settle)
      guard let self, self.isCurrent(tap, generation), let id = await passages.thread(at: point),
        self.isCurrent(tap, generation)
      else { return }
      self.onPassage(id)
    }
  }

  private func isCurrent(_ tap: Int, _ generation: Int) -> Bool {
    isLive && tap == taps && generation == passages?.generation && !gate.asking
  }

  private func finishesPreflight() async -> Bool {
    await withCheckedContinuation { continuation in
      preflightDone = continuation
      Task { [weak self] in
        try? await Task.sleep(for: Self.preflightLimit)
        self?.settlePreflight(false)
      }
    }
  }

  private func settlePreflight(_ finished: Bool) {
    preflightDone?.resume(returning: finished)
    preflightDone = nil
  }

  private func makeView(_ configuration: WKWebViewConfiguration) -> ReaderPageView {
    let view = ReaderPageView(frame: UIScreen.main.bounds, configuration: configuration)
    view.navigationDelegate = self
    view.uiDelegate = self
    view.allowsLinkPreview = false
    view.allowsBackForwardNavigationGestures = false
    view.isOpaque = false
    view.backgroundColor = .clear
    let touches = ReaderTouchRecognizer()
    touches.onTouch = { [weak self, weak view] outcome, touch in
      guard let self, let view, let point = TouchedLink.pagePoint(touch, in: view) else { return }
      self.taps += 1
      switch outcome {
      case .tap:
        self.gate.tapped()
        self.openPassage(at: point)
      case .hold: self.gate.held()
      case .none: break
      }
    }
    view.addGestureRecognizer(touches)
    return view
  }

  func show(fragment: String?) {
    guard isLive, phase == .shown, let content, let webView,
      let url = OfflineScheme.url(content, fragment: fragment), url != webView.url
    else { return }
    webView.load(URLRequest(url: url))
  }

  func close() { end(.closed) }

  private func end(_ last: Phase) {
    guard phase != .closed, phase != .unsafe else { return }
    phase = last
    settlePreflight(false)
    handler?.close()
    onLink = { _ in }
    onPassage = { _ in }
    onCommentSelection = nil
    if let webView { marks?.remove(from: webView) }
    marks = nil
    passages = nil
    webView?.stopLoading()
    webView?.navigationDelegate = nil
    webView?.uiDelegate = nil
    webView?.configuration.userContentController.removeAllUserScripts()
    webView?.loadHTMLString("", baseURL: nil)
    webView?.removeFromSuperview()
    webView = nil
    content = nil
  }

  func webView(
    _ webView: WKWebView, decidePolicyFor action: WKNavigationAction
  ) async -> WKNavigationActionPolicy {
    guard let url = action.request.url, let document, let content else { return .cancel }
    let decision = OfflineNavigation.decide(
      url, mainFrame: action.targetFrame?.isMainFrame, linkActivated: action.navigationType == .linkActivated,
      download: action.shouldPerformDownload, document: document, preflight: preflight)
    switch decision {
    case .allow: return .allow
    case .cancel: return .cancel
    case .consider(let url):
      consider(url, mainFrame: action.targetFrame?.isMainFrame ?? true, content: content, in: webView)
      return .cancel
    }
  }

  func webView(
    _ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse
  ) async -> WKNavigationResponsePolicy {
    guard let document,
      OfflineNavigation.allowsResponse(
        navigationResponse.response, mainFrame: navigationResponse.isForMainFrame, document: preflight ?? document)
    else { return .cancel }
    return .allow
  }

  private func consider(_ raw: URL, mainFrame: Bool, content: OfflineContent, in webView: WKWebView) {
    guard let url = OfflineLink.readerURL(raw, manifest: content.manifest) else { return }
    let policy = ReaderPolicy(readerURL: content.manifest.facts.readerURL, initial: nil, origin: instance)
    let navigation = policy.decide(ReaderNavigationRequest(url: url, mainFrame: mainFrame, userActivated: true))
    guard let link = OfflineLink.of(navigation, manifest: content.manifest) else { return }
    guard case .outside = link else {
      onLink(link)
      return
    }
    if gate.ask(assistive: assistive()) { confirm(url, in: webView) { $0.onLink(link) } }
  }

  private func confirm(_ url: URL, in webView: WKWebView, then proceed: @escaping @MainActor (OfflineReader) -> Void) {
    let answer: @MainActor (Bool) -> Void = { [weak self] opens in
      guard let self else { return }
      self.gate.answered(opens: opens)
      if opens, self.isLive { proceed(self) }
    }
    if let ask { return ask(url, answer) }
    var presenter = webView.window?.rootViewController
    while let presented = presenter?.presentedViewController, !presented.isBeingDismissed { presenter = presented }
    guard let presenter else {
      gate.answered(opens: true)
      return
    }
    let question = OfflineLinkQuestion.controller(url, answer: answer)
    presenter.present(question, animated: true)
  }

  func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
    guard preflight == nil else { return }
    committed = true
    taps += 1
    passages?.documentChanged()
  }

  func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
    guard preflight == nil else {
      settlePreflight(true)
      return
    }
    Task { [weak self, weak webView] in
      guard let webView else { return }
      let origin = try? await webView.callAsyncJavaScript(
        "return self.origin", arguments: [:], in: nil, contentWorld: OfflineLockdown.mediaWorld)
      guard let self, self.isLive, self.webView === webView else { return }
      if origin as? String == "null" { self.phase = .shown } else { self.end(.unsafe) }
    }
  }

  func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
    failed(error)
  }

  func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
    failed(error)
  }

  private func failed(_ error: Error) {
    if (error as NSError).code != NSURLErrorCancelled, phase != .shown { end(.failed) }
  }

  func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
    end(.failed)
  }

  func webView(
    _ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for action: WKNavigationAction,
    windowFeatures: WKWindowFeatures
  ) -> WKWebView? {
    nil
  }

  func webView(
    _ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin,
    initiatedByFrame frame: WKFrameInfo, type: WKMediaCaptureType,
    decisionHandler: @escaping (WKPermissionDecision) -> Void
  ) {
    decisionHandler(.deny)
  }

  func webView(
    _ webView: WKWebView, requestDeviceOrientationAndMotionPermissionFor origin: WKSecurityOrigin,
    initiatedByFrame frame: WKFrameInfo, decisionHandler: @escaping (WKPermissionDecision) -> Void
  ) {
    decisionHandler(.deny)
  }
}

@MainActor
enum OfflineReplayer {
  static let limit: Duration = .seconds(8)
  static let quiet: Duration = .milliseconds(1500)

  static func run(_ content: OfflineContent) async -> OfflineReplayOutcome {
    await run(content, lockdown: .system, limit: limit, quiet: quiet)
  }

  static func run(
    _ content: OfflineContent, lockdown: OfflineLockdown, limit: Duration, quiet: Duration
  ) async -> OfflineReplayOutcome {
    let reader = OfflineReader(lockdown: lockdown)
    let opening = Task { await reader.open(content, fragment: nil) }
    defer {
      opening.cancel()
      reader.close()
    }
    let clock = ContinuousClock()
    let end = clock.now.advanced(by: limit)
    var count = 0
    var settled = clock.now
    while clock.now < end, !Task.isCancelled {
      try? await Task.sleep(for: .milliseconds(100))
      if reader.phase == .unsafe { return .unsafe }
      if reader.phase == .failed { break }
      guard let handler = reader.handler else { continue }
      if handler.requests != count || reader.phase != .shown {
        count = handler.requests
        settled = clock.now
      } else if settled.duration(to: clock.now) >= quiet {
        return handler.misses.isEmpty ? .complete : .missing(handler.misses.count)
      }
    }
    if reader.phase == .unsafe { return .unsafe }
    let misses = reader.handler?.misses.count ?? 0
    return misses == 0 ? .unfinished : .missing(misses)
  }
}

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
      + "media-src data: blob:; connect-src 'none'; worker-src 'none'; frame-src 'none'; object-src 'none'; "
      + "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
  }

  static func withoutFragment(_ url: URL) -> String {
    url.absoluteString.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false).first.map(String.init) ?? ""
  }
}

enum OfflineAnswer: Equatable {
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
    if path == content.document.html.path {
      let main = request.mainDocumentURL.map(OfflineScheme.withoutFragment)
      return components.percentEncodedQuery == nil && main == OfflineScheme.withoutFragment(url)
        ? .document(content.document.html) : .refused
    }
    guard let entry = content.document.resources.first(where: { $0.path == path }) else { return .missing }
    if path.hasPrefix("/ds/"), components.percentEncodedQuery != nil { return .missing }
    return .resource(entry)
  }
}

@MainActor
final class OfflineSchemeHandler: NSObject, WKURLSchemeHandler {
  private let content: OfflineContent
  private var active: Set<ObjectIdentifier> = []
  private(set) var misses: Set<String> = []
  private(set) var requests = 0

  init(content: OfflineContent) { self.content = content }

  func webView(_ webView: WKWebView, start task: any WKURLSchemeTask) {
    requests += 1
    let answer = OfflineAnswer.of(task.request, content: content)
    switch answer {
    case .refused:
      task.didFailWithError(URLError(.noPermissionsToReadFile))
    case .missing:
      misses.insert(task.request.url?.path ?? "")
      task.didFailWithError(URLError(.resourceUnavailable))
    case .document(let entry), .resource(let entry):
      let id = ObjectIdentifier(task)
      active.insert(id)
      let content = content
      Task { [weak self] in
        let data = await Task.detached { content.data(entry) }.value
        guard let self, self.active.remove(id) != nil else { return }
        guard let data, let response = self.response(task.request, entry: entry, answer: answer, size: data.count) else {
          self.misses.insert(entry.path)
          task.didFailWithError(URLError(.resourceUnavailable))
          return
        }
        task.didReceive(response)
        task.didReceive(data)
        task.didFinish()
      }
    }
  }

  func webView(_ webView: WKWebView, stop task: any WKURLSchemeTask) {
    active.remove(ObjectIdentifier(task))
  }

  private func response(
    _ request: URLRequest, entry: OfflineEntry, answer: OfflineAnswer, size: Int
  ) -> HTTPURLResponse? {
    guard let url = request.url else { return nil }
    var headers = [
      "Content-Length": "\(size)", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
      "Cache-Control": "no-store", "X-DNS-Prefetch-Control": "off",
    ]
    if case .document = answer {
      headers["Content-Type"] = "text/html; charset=utf-8"
      headers["Content-Security-Policy"] = OfflineScheme.policy(content)
      headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), display-capture=()"
    } else {
      headers["Content-Type"] = entry.type.hasPrefix("text/") || entry.type.hasSuffix("javascript")
        ? "\(entry.type); charset=utf-8" : entry.type
      headers["Access-Control-Allow-Origin"] = "*"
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
    let drawn =
      "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 320 180'><rect width='320' height='180' fill='#8a8f98'/>"
      + "<text x='160' y='96' font-family='-apple-system' font-size='14' fill='#fff' text-anchor='middle'>\(text)</text></svg>"
    let poster = "data:image/svg+xml;base64," + Data(drawn.utf8).base64EncodedString()
    return """
      for (const media of document.querySelectorAll('video, audio')) {
        if (media.matches('video')) media.poster = '\(poster)';
        media.controls = false;
        media.style.opacity = '0.6';
      }
      """
  }

  func configuration(handler: OfflineSchemeHandler, mediaText: String) async throws -> WKWebViewConfiguration {
    let configuration = WKWebViewConfiguration()
    let store = WKWebsiteDataStore.nonPersistent()
    var dead = ProxyConfiguration(socksv5Proxy: .hostPort(host: "127.0.0.1", port: 9))
    dead.allowFailover = false
    proxies(store, [dead])
    guard store.proxyConfigurations.count == 1, store.proxyConfigurations.allSatisfy({ !$0.allowFailover }) else {
      throw OfflineLockdownError.proxy
    }
    configuration.websiteDataStore = store
    guard let rules = try? await compile() else { throw OfflineLockdownError.rules }
    configuration.userContentController.add(rules)
    configuration.userContentController.addUserScript(
      WKUserScript(source: Self.removals, injectionTime: .atDocumentStart, forMainFrameOnly: false, in: .page))
    configuration.userContentController.addUserScript(
      WKUserScript(
        source: Self.mediaNote(mediaText), injectionTime: .atDocumentEnd, forMainFrameOnly: true, in: Self.mediaWorld))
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
    _ url: URL, mainFrame: Bool?, linkActivated: Bool, download: Bool, document: URL
  ) -> OfflineNavigation {
    guard !download else { return .cancel }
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
  case page(String?, fragment: String?)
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
      guard let document = manifest.document(pageID: pageID), version == nil || version == document.version else {
        return .notSaved
      }
      return .page(pageID, fragment: fragment)
    case .openArtifact(let link):
      return .artifact(link)
    case .openOutside(let url):
      if let reader = URL(string: manifest.readerOrigin), RedirectGuard.sameOrigin(url, reader) { return .notSaved }
      return .outside(url)
    }
  }
}

struct OfflineLinkGate {
  private var gate: ReaderLinkGate

  init(now: @escaping () -> TimeInterval = { ProcessInfo.processInfo.systemUptime }) {
    gate = ReaderLinkGate(now: now)
  }

  mutating func tapped(at point: CGPoint) { gate.tapped(at: point) }

  mutating func held() { gate.held() }

  mutating func confirmationEnded(declined: Bool) { gate.confirmationEnded(declined: declined) }

  mutating func decide(
    url: URL, mainFrame: Bool, assistive: Bool, policy: ReaderPolicy
  ) -> ReaderVerdict {
    let verdict = gate.decide(
      url: url, mainFrame: mainFrame, linkActivated: true, assistive: assistive, policy: policy)
    guard case .check(let navigation, _) = verdict else { return verdict }
    return gate.resolve(navigation, matchesTouchedLink: false)
  }
}

@MainActor
@Observable
final class OfflineReader: NSObject, WKNavigationDelegate, WKUIDelegate {
  enum Phase: Equatable {
    case preparing
    case loading
    case shown
    case failed
  }

  private(set) var phase: Phase = .preparing
  private(set) var webView: WKWebView?
  @ObservationIgnored private(set) var handler: OfflineSchemeHandler?
  @ObservationIgnored private var content: OfflineContent?
  @ObservationIgnored private var document: URL?
  @ObservationIgnored private var gate = OfflineLinkGate()
  @ObservationIgnored private let lockdown: OfflineLockdown
  @ObservationIgnored private var started = false
  @ObservationIgnored var instance: URL?
  @ObservationIgnored var onLink: (OfflineLink) -> Void = { _ in }

  init(lockdown: OfflineLockdown? = nil) {
    self.lockdown = lockdown ?? .system
  }

  func open(_ content: OfflineContent, fragment: String?) async {
    guard !started else { return }
    started = true
    let handler = OfflineSchemeHandler(content: content)
    guard let url = OfflineScheme.url(content, fragment: fragment),
      let configuration = try? await lockdown.configuration(handler: handler, mediaText: OfflineText.mediaNotSaved)
    else {
      phase = .failed
      return
    }
    self.handler = handler
    self.content = content
    document = url
    let view = WKWebView(frame: UIScreen.main.bounds, configuration: configuration)
    view.navigationDelegate = self
    view.uiDelegate = self
    view.allowsLinkPreview = false
    view.allowsBackForwardNavigationGestures = false
    view.isOpaque = false
    view.backgroundColor = .clear
    let touches = ReaderTouchRecognizer()
    touches.onTouch = { [weak self, weak view] outcome, touch in
      guard let self, let view, let point = TouchedLink.pagePoint(touch, in: view) else { return }
      switch outcome {
      case .tap: self.gate.tapped(at: point)
      case .hold: self.gate.held()
      case .none: break
      }
    }
    view.addGestureRecognizer(touches)
    webView = view
    phase = .loading
    view.load(URLRequest(url: url))
  }

  func show(fragment: String?) {
    guard let content, let webView, let url = OfflineScheme.url(content, fragment: fragment), url != webView.url else {
      return
    }
    webView.load(URLRequest(url: url))
  }

  func close() {
    webView?.stopLoading()
    webView?.navigationDelegate = nil
    webView?.uiDelegate = nil
    webView?.configuration.userContentController.removeAllUserScripts()
    webView?.removeFromSuperview()
    webView = nil
    handler = nil
    content = nil
    phase = .failed
  }

  func webView(
    _ webView: WKWebView, decidePolicyFor action: WKNavigationAction
  ) async -> WKNavigationActionPolicy {
    guard let url = action.request.url, let document, let content else { return .cancel }
    let decision = OfflineNavigation.decide(
      url, mainFrame: action.targetFrame?.isMainFrame, linkActivated: action.navigationType == .linkActivated,
      download: action.shouldPerformDownload, document: document)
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
        navigationResponse.response, mainFrame: navigationResponse.isForMainFrame, document: document)
    else { return .cancel }
    return .allow
  }

  private func consider(_ raw: URL, mainFrame: Bool, content: OfflineContent, in webView: WKWebView) {
    guard let url = OfflineLink.readerURL(raw, manifest: content.manifest) else { return }
    let policy = ReaderPolicy(readerURL: content.manifest.facts.readerURL, initial: nil, origin: instance)
    switch gate.decide(url: url, mainFrame: mainFrame, assistive: ReaderAssistance.active, policy: policy) {
    case .proceed(let navigation), .check(let navigation, _):
      if let link = OfflineLink.of(navigation, manifest: content.manifest) { follow(link, in: webView) }
    case .confirm(let navigation):
      guard let link = OfflineLink.of(navigation, manifest: content.manifest) else {
        gate.confirmationEnded(declined: false)
        return
      }
      if link == .notSaved {
        gate.confirmationEnded(declined: false)
        onLink(link)
      } else {
        confirm(url, in: webView) { $0.onLink(link) }
      }
    }
  }

  private func follow(_ link: OfflineLink, in webView: WKWebView) {
    if case .outside = link { return }
    onLink(link)
  }

  private func confirm(_ url: URL, in webView: WKWebView, then proceed: @escaping @MainActor (OfflineReader) -> Void) {
    let alert = UIAlertController(
      title: PhoneText.openDestination(ArtifactReading.destination(url)),
      message: String(url.absoluteString.prefix(400)), preferredStyle: .alert)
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
    Task { [weak self] in
      let origin = try? await webView.callAsyncJavaScript(
        "return self.origin", arguments: [:], in: nil, contentWorld: OfflineLockdown.mediaWorld)
      guard let self, self.webView === webView else { return }
      if origin as? String == "null" { self.phase = .shown } else { self.close() }
    }
  }

  func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
    if (error as NSError).code != NSURLErrorCancelled, phase != .shown { phase = .failed }
  }

  func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
    if (error as NSError).code != NSURLErrorCancelled, phase != .shown { phase = .failed }
  }

  func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
    phase = .failed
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
    await reader.open(content, fragment: nil)
    guard let handler = reader.handler else { return .unsafe }
    defer { reader.close() }
    let clock = ContinuousClock()
    let end = clock.now.advanced(by: limit)
    var count = handler.requests
    var settled = clock.now
    while clock.now < end, !Task.isCancelled, reader.phase != .failed {
      try? await Task.sleep(for: .milliseconds(100))
      if handler.requests != count || reader.phase != .shown {
        count = handler.requests
        settled = clock.now
      } else if settled.duration(to: clock.now) >= quiet {
        return handler.misses.isEmpty ? .complete : .missing(handler.misses.count)
      }
    }
    return handler.misses.isEmpty ? .unfinished : .missing(handler.misses.count)
  }
}

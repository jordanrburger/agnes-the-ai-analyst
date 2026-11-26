import AgnesCore
import SwiftUI
import WebKit

struct ReaderWebView: NSViewRepresentable {
  let url: URL
  let policy: RemoteReaderPolicy
  let attempt: Int
  let onLoad: @MainActor (Int) -> Bool
  let onNavigate: @MainActor (RemoteReaderNavigation) -> Void
  let onAnswer: @MainActor (Int, Int) -> Bool
  let onFail: @MainActor (Int) -> Void
  let onFinish: @MainActor (Int) -> Void
  let passages: PassageReader
  let offersComment: @MainActor (Bool) -> Bool
  let onCommentSelection: @MainActor () -> Void
  let onPassage: @MainActor (String) -> Void

  static let clickSettle: Duration = .milliseconds(350)

  func makeCoordinator() -> Coordinator {
    Coordinator(
      policy: policy, onNavigate: onNavigate, onAnswer: onAnswer, onFail: onFail, onFinish: onFinish,
      passages: passages, onPassage: onPassage)
  }

  func makeNSView(context: Context) -> WKWebView {
    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .nonPersistent()
    configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
    let coordinator = context.coordinator
    coordinator.script.install(in: configuration)
    let view = ReaderPassageWebView(frame: .zero, configuration: configuration)
    view.navigationDelegate = coordinator
    view.uiDelegate = coordinator
    view.allowsLinkPreview = false
    view.allowsBackForwardNavigationGestures = false
    view.offersComment = offersComment
    view.onComment = onCommentSelection
    view.onClick = { [weak coordinator] point, press in coordinator?.clicked(at: point, press: press) }
    coordinator.attach(view)
    return view
  }

  func updateNSView(_ view: WKWebView, context: Context) {
    let coordinator = context.coordinator
    coordinator.policy = policy
    coordinator.onNavigate = onNavigate
    coordinator.onAnswer = onAnswer
    coordinator.onFail = onFail
    coordinator.onFinish = onFinish
    coordinator.onPassage = onPassage
    if let view = view as? ReaderPassageWebView {
      view.offersComment = offersComment
      view.onComment = onCommentSelection
    }
    guard coordinator.loaded != url || coordinator.attempt != attempt else { return }
    guard onLoad(attempt) else { return }
    coordinator.loaded = url
    coordinator.attempt = attempt
    coordinator.refusing = false
    view.load(URLRequest(url: url))
  }

  static func dismantleNSView(_ view: WKWebView, coordinator: Coordinator) {
    view.stopLoading()
    view.navigationDelegate = nil
    view.uiDelegate = nil
    coordinator.detach(from: view)
  }

  @MainActor
  final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
    var policy: RemoteReaderPolicy
    var onNavigate: @MainActor (RemoteReaderNavigation) -> Void
    var onAnswer: @MainActor (Int, Int) -> Bool
    var onFail: @MainActor (Int) -> Void
    var onFinish: @MainActor (Int) -> Void
    var onPassage: @MainActor (String) -> Void
    var loaded: URL?
    var attempt = 0
    var refusing = false
    let script = WebPassageScript()
    private let passages: PassageReader
    private weak var view: ReaderPassageWebView?

    init(
      policy: RemoteReaderPolicy, onNavigate: @escaping @MainActor (RemoteReaderNavigation) -> Void,
      onAnswer: @escaping @MainActor (Int, Int) -> Bool, onFail: @escaping @MainActor (Int) -> Void,
      onFinish: @escaping @MainActor (Int) -> Void, passages: PassageReader,
      onPassage: @escaping @MainActor (String) -> Void
    ) {
      self.policy = policy
      self.onNavigate = onNavigate
      self.onAnswer = onAnswer
      self.onFail = onFail
      self.onFinish = onFinish
      self.passages = passages
      self.onPassage = onPassage
    }

    func attach(_ view: ReaderPassageWebView) {
      self.view = view
      script.attach(view)
      script.onSelection = { [weak passages, weak script] in
        guard let passages, let script else { return }
        Task { await passages.selectionChanged(from: script) }
      }
      passages.attach(script)
    }

    func detach(from view: WKWebView) {
      script.remove(from: view)
      if let view = view as? ReaderPassageWebView {
        view.offersComment = { _ in false }
        view.onComment = {}
        view.onClick = { _, _ in }
      }
      if self.view === view { self.view = nil }
      passages.documentChanged()
    }

    func clicked(at point: CGPoint, press: Int) {
      guard !passages.hasSelection, let view else { return }
      let generation = passages.generation
      let document = loaded
      Task { [weak self, weak view] in
        try? await Task.sleep(for: ReaderWebView.clickSettle)
        guard let self, let view, self.isCurrent(press, generation, document, view) else { return }
        let offset = ReaderPassagePoint.offset(await self.script.call(ReaderPassagePoint.scroll, [:]))
        guard let offset, self.isCurrent(press, generation, document, view) else { return }
        let page = CGPoint(x: point.x + offset.x, y: point.y + offset.y)
        guard let id = await self.passages.thread(at: page), self.isCurrent(press, generation, document, view)
        else { return }
        self.onPassage(id)
      }
    }

    private func isCurrent(_ press: Int, _ generation: Int, _ document: URL?, _ view: ReaderPassageWebView) -> Bool {
      press == view.presses && generation == passages.generation && document == loaded && self.view === view
        && view.navigationDelegate === self
    }

    func webView(
      _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction
    ) async -> WKNavigationActionPolicy {
      guard let url = navigationAction.request.url else { return .cancel }
      let verdict = policy.decide(
        RemoteReaderNavigationRequest(
          url: url, mainFrame: navigationAction.targetFrame?.isMainFrame ?? true,
          userActivated: navigationAction.navigationType == .linkActivated))
      switch verdict {
      case .allow:
        return .allow
      case .cancel:
        return .cancel
      case .showPage, .openArtifact, .openOutside:
        onNavigate(verdict)
        return .cancel
      }
    }

    func webView(
      _ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse
    ) async -> WKNavigationResponsePolicy {
      guard navigationResponse.isForMainFrame, let http = navigationResponse.response as? HTTPURLResponse,
        http.url?.path == loaded?.path
      else { return .allow }
      if onAnswer(attempt, http.statusCode) { return .allow }
      refusing = true
      return .cancel
    }

    func webView(
      _ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
      for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
      guard let url = navigationAction.request.url, navigationAction.navigationType == .linkActivated else {
        return nil
      }
      let verdict = policy.decide(RemoteReaderNavigationRequest(url: url, mainFrame: true, userActivated: true))
      switch verdict {
      case .showPage, .openArtifact, .openOutside:
        onNavigate(verdict)
      case .allow, .cancel:
        break
      }
      return nil
    }

    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) {
      passages.documentChanged()
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
      onFinish(attempt)
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
      if !refusing, (error as NSError).code != NSURLErrorCancelled { onFail(attempt) }
    }

    func webView(
      _ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error
    ) {
      if !refusing, (error as NSError).code != NSURLErrorCancelled { onFail(attempt) }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
      passages.documentChanged()
      onFail(attempt)
    }
  }
}

final class ReaderPassageWebView: WKWebView {
  private static let copyItem = "WKMenuItemIdentifierCopy"
  private static let clickSlop: CGFloat = 4

  var offersComment: @MainActor (Bool) -> Bool = { _ in false }
  var onComment: @MainActor () -> Void = {}
  var onClick: @MainActor (CGPoint, Int) -> Void = { _, _ in }
  private(set) var presses = 0
  private var pressed: CGPoint?

  override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) {
    super.willOpenMenu(menu, with: event)
    let copies = menu.items.contains { $0.identifier?.rawValue == Self.copyItem }
    guard offersComment(copies) else { return }
    let item = NSMenuItem(
      title: Vocabulary.commentsOnSelection, action: #selector(commentOnSelection), keyEquivalent: "")
    item.target = self
    menu.insertItem(item, at: 0)
    menu.insertItem(.separator(), at: 1)
  }

  @objc private func commentOnSelection() {
    onComment()
  }

  override func mouseDown(with event: NSEvent) {
    presses += 1
    let plain = event.modifierFlags.isDisjoint(with: [.shift, .command, .control, .option])
    pressed = event.clickCount == 1 && plain ? convert(event.locationInWindow, from: nil) : nil
    super.mouseDown(with: event)
  }

  override func mouseUp(with event: NSEvent) {
    super.mouseUp(with: event)
    guard let start = pressed else { return }
    pressed = nil
    let end = convert(event.locationInWindow, from: nil)
    guard event.clickCount == 1, hypot(end.x - start.x, end.y - start.y) <= Self.clickSlop,
      let point = ReaderPassagePoint.client(end, in: self)
    else { return }
    onClick(point, presses)
  }
}

enum ReaderPassagePoint {
  static let scroll = "return [window.scrollX, window.scrollY];"

  @MainActor
  static func client(_ point: CGPoint, in view: WKWebView) -> CGPoint? {
    let scale = view.pageZoom * view.magnification
    guard scale > 0, view.bounds.contains(point) else { return nil }
    let top = view.isFlipped ? point.y : view.bounds.height - point.y
    return CGPoint(x: point.x / scale, y: top / scale)
  }

  static func offset(_ answer: Any?) -> CGPoint? {
    guard let values = answer as? [Any], values.count == 2,
      let left = (values[0] as? NSNumber)?.doubleValue, let top = (values[1] as? NSNumber)?.doubleValue,
      left.isFinite, top.isFinite
    else { return nil }
    return CGPoint(x: left, y: top)
  }
}

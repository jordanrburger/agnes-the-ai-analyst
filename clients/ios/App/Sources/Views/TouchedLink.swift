import WebKit

@MainActor
enum TouchedLink {
  static let timeout: TimeInterval = 0.3

  static let script = """
    const property = (type, name) => Object.getOwnPropertyDescriptor(type.prototype, name).get;
    const shadowRoot = property(Element, 'shadowRoot');
    const assignedSlot = property(Element, 'assignedSlot');
    const parentNode = property(Node, 'parentNode');
    const host = property(ShadowRoot, 'host');
    const href = property(HTMLAnchorElement, 'href');
    const view = window.visualViewport;
    const left = pageX - (view.pageLeft - view.offsetLeft);
    const top = pageY - (view.pageTop - view.offsetTop);
    let found = Document.prototype.elementFromPoint.call(document, left, top);
    for (let depth = 0; found && depth < 64; depth += 1) {
      const root = shadowRoot.call(found);
      const inner = root ? ShadowRoot.prototype.elementFromPoint.call(root, left, top) : null;
      if (!inner || inner === found) break;
      found = inner;
    }
    let node = found;
    for (let depth = 0; node && depth < 4096; depth += 1) {
      if (node instanceof HTMLAnchorElement && Element.prototype.hasAttribute.call(node, 'href')) {
        return href.call(node);
      }
      const slot = node instanceof Element ? assignedSlot.call(node) : null;
      node = slot || parentNode.call(node) || (node instanceof ShadowRoot ? host.call(node) : null);
    }
    return null;
    """

  static func href(at point: CGPoint, in webView: WKWebView) async -> String? {
    await withCheckedContinuation { continuation in
      let answer = Answer(continuation)
      Task {
        try? await Task.sleep(nanoseconds: UInt64(timeout * 1_000_000_000))
        answer.finish(nil)
      }
      webView.callAsyncJavaScript(
        script, arguments: ["pageX": Double(point.x), "pageY": Double(point.y)], in: nil, in: .defaultClient
      ) { result in
        answer.finish((try? result.get()) as? String)
      }
    }
  }

  static func pagePoint(_ touch: UITouch, in webView: WKWebView) -> CGPoint? {
    let scale = webView.scrollView.zoomScale
    guard scale > 0 else { return nil }
    let point = touch.location(in: webView.scrollView)
    return CGPoint(x: point.x / scale, y: point.y / scale)
  }

  @MainActor
  private final class Answer {
    private var continuation: CheckedContinuation<String?, Never>?

    init(_ continuation: CheckedContinuation<String?, Never>) {
      self.continuation = continuation
    }

    func finish(_ value: String?) {
      continuation?.resume(returning: value)
      continuation = nil
    }
  }
}

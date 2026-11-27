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

  func makeCoordinator() -> Coordinator {
    Coordinator(policy: policy, onNavigate: onNavigate, onAnswer: onAnswer, onFail: onFail, onFinish: onFinish)
  }

  func makeNSView(context: Context) -> WKWebView {
    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .nonPersistent()
    configuration.preferences.javaScriptCanOpenWindowsAutomatically = false
    let view = WKWebView(frame: .zero, configuration: configuration)
    view.navigationDelegate = context.coordinator
    view.uiDelegate = context.coordinator
    view.allowsLinkPreview = false
    view.allowsBackForwardNavigationGestures = false
    return view
  }

  func updateNSView(_ view: WKWebView, context: Context) {
    let coordinator = context.coordinator
    coordinator.policy = policy
    coordinator.onNavigate = onNavigate
    coordinator.onAnswer = onAnswer
    coordinator.onFail = onFail
    coordinator.onFinish = onFinish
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
  }

  @MainActor
  final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate {
    var policy: RemoteReaderPolicy
    var onNavigate: @MainActor (RemoteReaderNavigation) -> Void
    var onAnswer: @MainActor (Int, Int) -> Bool
    var onFail: @MainActor (Int) -> Void
    var onFinish: @MainActor (Int) -> Void
    var loaded: URL?
    var attempt = 0
    var refusing = false

    init(
      policy: RemoteReaderPolicy, onNavigate: @escaping @MainActor (RemoteReaderNavigation) -> Void,
      onAnswer: @escaping @MainActor (Int, Int) -> Bool, onFail: @escaping @MainActor (Int) -> Void,
      onFinish: @escaping @MainActor (Int) -> Void
    ) {
      self.policy = policy
      self.onNavigate = onNavigate
      self.onAnswer = onAnswer
      self.onFail = onFail
      self.onFinish = onFinish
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
      onFail(attempt)
    }
  }
}

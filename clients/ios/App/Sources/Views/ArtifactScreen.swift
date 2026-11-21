import AgnesCore
import SwiftUI
import UIKit
import WebKit

struct ArtifactScreen: View {
  @Environment(AppModel.self) private var app
  let route: ArtifactRoute
  let api: AgnesAPI

  @State private var info: ArtifactInfo?
  @State private var pages: [ArtifactPageInfo] = []
  @State private var pageID: String?
  @State private var embedURL: URL?
  @State private var webLoaded = false
  @State private var failure: String?
  @State private var attempt = 0

  var body: some View {
    ZStack {
      Paper.canvas.ignoresSafeArea()
      if let failure {
        ListMessage(title: nil, message: failure, tone: Paper.dangerInk, actionTitle: PhoneText.tryAgain) {
          attempt += 1
        }
      } else {
        if let embedURL, let host = ArtifactReading.readerHost(info?.readerURL) {
          ReaderWebView(
            url: embedURL, readerHost: host,
            onFinish: { webLoaded = true },
            onFail: {
              webLoaded = false
              failure = PhoneText.artifactFailed
            }
          )
          .opacity(webLoaded ? 1 : 0)
        }
        if !webLoaded { ReaderSkeleton() }
      }
    }
    .navigationTitle(info?.title ?? route.title)
    .navigationBarTitleDisplayMode(.inline)
    .toolbar {
      ToolbarItemGroup(placement: .topBarTrailing) {
        if !pages.isEmpty { contentsMenu }
        if let link = currentReaderLink {
          ShareLink(item: link) {
            Image(systemName: "square.and.arrow.up")
              .accessibilityLabel(PhoneText.share)
          }
          Button {
            UIApplication.shared.open(link)
          } label: {
            Image(systemName: "safari")
              .accessibilityLabel(PhoneText.openInSafari)
          }
        }
      }
    }
    .task(id: LoadKey(pageID: pageID, attempt: attempt)) { await load() }
  }

  private var contentsMenu: some View {
    Menu {
      Picker(PhoneText.contents, selection: $pageID) {
        Text(PhoneText.homePage).tag(String?.none)
        ForEach(pages) { page in
          Text(page.title).tag(Optional(page.id))
        }
      }
    } label: {
      Image(systemName: "list.bullet")
        .accessibilityLabel(PhoneText.contents)
    }
  }

  private var currentReaderLink: URL? {
    let raw = pageID.flatMap { id in pages.first { $0.id == id }?.readerURL } ?? info?.readerURL
    guard let raw, let url = URL(string: raw), url.scheme?.lowercased() == "https" else { return nil }
    return url
  }

  private func load() async {
    failure = nil
    webLoaded = false
    embedURL = nil
    do {
      if info == nil {
        async let detail = api.artifact(id: route.id)
        async let listed = pagesOrEmpty()
        info = try await detail
        pages = await listed
      }
      guard let info else { return }
      guard let readerURL = info.readerURL, ArtifactReading.readerHost(readerURL) != nil else {
        failure = PhoneText.artifactNoReader
        return
      }
      let page = pageID.flatMap { id in pages.first { $0.id == id } }
      guard let version = page == nil ? info.headVersion : page?.headVersion else {
        failure = PhoneText.artifactNoVersion
        return
      }
      let code = try await api.embedCode(artifactID: info.id, version: version, pageID: page?.id)
      guard !Task.isCancelled else { return }
      guard
        let url = ArtifactReading.embedURL(readerURL: readerURL, version: version, pageID: page?.id, code: code)
      else {
        failure = PhoneText.artifactFailed
        return
      }
      embedURL = url
    } catch APIError.unauthorized {
      app.expire()
    } catch {
      guard !Task.isCancelled else { return }
      let message = (error as? APIError)?.userMessage
      failure = message.map { "\(PhoneText.artifactFailed) \($0)" } ?? PhoneText.artifactFailed
    }
  }

  private func pagesOrEmpty() async -> [ArtifactPageInfo] {
    (try? await api.artifactPages(id: route.id)) ?? []
  }
}

private struct LoadKey: Equatable {
  let pageID: String?
  let attempt: Int
}

private struct ReaderSkeleton: View {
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

struct ReaderWebView: UIViewRepresentable {
  let url: URL
  let readerHost: String
  let onFinish: () -> Void
  let onFail: () -> Void

  func makeCoordinator() -> Coordinator {
    Coordinator(readerHost: readerHost, onFinish: onFinish, onFail: onFail)
  }

  func makeUIView(context: Context) -> WKWebView {
    let configuration = WKWebViewConfiguration()
    configuration.websiteDataStore = .nonPersistent()
    let view = WKWebView(frame: .zero, configuration: configuration)
    view.navigationDelegate = context.coordinator
    view.allowsLinkPreview = false
    view.isOpaque = false
    view.backgroundColor = .clear
    return view
  }

  func updateUIView(_ view: WKWebView, context: Context) {
    context.coordinator.readerHost = readerHost
    context.coordinator.onFinish = onFinish
    context.coordinator.onFail = onFail
    guard context.coordinator.loaded != url else { return }
    context.coordinator.loaded = url
    view.load(URLRequest(url: url))
  }

  static func dismantleUIView(_ view: WKWebView, coordinator: Coordinator) {
    view.stopLoading()
    view.navigationDelegate = nil
  }

  @MainActor
  final class Coordinator: NSObject, WKNavigationDelegate {
    var readerHost: String
    var onFinish: () -> Void
    var onFail: () -> Void
    var loaded: URL?

    init(readerHost: String, onFinish: @escaping () -> Void, onFail: @escaping () -> Void) {
      self.readerHost = readerHost
      self.onFinish = onFinish
      self.onFail = onFail
    }

    func webView(
      _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction
    ) async -> WKNavigationActionPolicy {
      guard let url = navigationAction.request.url else { return .cancel }
      let scheme = url.scheme?.lowercased()
      let mainFrame = navigationAction.targetFrame?.isMainFrame ?? true
      if scheme == "about" || scheme == "data" || scheme == "blob" {
        return mainFrame ? .cancel : .allow
      }
      let followsLink = navigationAction.navigationType == .linkActivated
      guard mainFrame || followsLink else { return .allow }
      if ArtifactReading.stays(url, onReaderHost: readerHost) {
        if navigationAction.targetFrame == nil {
          webView.load(navigationAction.request)
          return .cancel
        }
        return .allow
      }
      if ArtifactReading.opensOutside(url) { UIApplication.shared.open(url, options: [:], completionHandler: nil) }
      return .cancel
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
      onFinish()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
      if (error as NSError).code != NSURLErrorCancelled { onFail() }
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
      if (error as NSError).code != NSURLErrorCancelled { onFail() }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
      onFail()
    }
  }
}

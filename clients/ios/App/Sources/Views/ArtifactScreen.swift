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
        if let embedURL, ArtifactReading.readerHost(info?.readerURL) != nil {
          ReaderWebView(
            url: embedURL, policy: ReaderPolicy(readerURL: info?.readerURL, initial: embedURL),
            onFinish: { webLoaded = true },
            onFail: {
              webLoaded = false
              failure = PhoneText.artifactFailed
            },
            onPage: showPage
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

  private func showPage(_ id: String?, link: URL) {
    if id == nil || pages.contains(where: { $0.id == id }) {
      pageID = id
    } else {
      UIApplication.shared.open(link)
    }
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
  let policy: ReaderPolicy
  let onFinish: () -> Void
  let onFail: () -> Void
  let onPage: (String?, URL) -> Void

  func makeCoordinator() -> Coordinator {
    Coordinator(policy: policy, onFinish: onFinish, onFail: onFail, onPage: onPage)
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
    context.coordinator.policy = policy
    context.coordinator.onFinish = onFinish
    context.coordinator.onFail = onFail
    context.coordinator.onPage = onPage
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
    var policy: ReaderPolicy
    var onFinish: () -> Void
    var onFail: () -> Void
    var onPage: (String?, URL) -> Void
    var loaded: URL?

    init(
      policy: ReaderPolicy, onFinish: @escaping () -> Void, onFail: @escaping () -> Void,
      onPage: @escaping (String?, URL) -> Void
    ) {
      self.policy = policy
      self.onFinish = onFinish
      self.onFail = onFail
      self.onPage = onPage
    }

    func webView(
      _ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction
    ) async -> WKNavigationActionPolicy {
      guard let url = navigationAction.request.url else { return .cancel }
      let request = ReaderNavigationRequest(
        url: url,
        mainFrame: navigationAction.targetFrame?.isMainFrame ?? true,
        userActivated: navigationAction.navigationType == .linkActivated)
      switch policy.decide(request) {
      case .allow:
        return .allow
      case .cancel:
        return .cancel
      case .showPage(let id):
        onPage(id, url)
        return .cancel
      case .openOutside(let target):
        UIApplication.shared.open(target, options: [:], completionHandler: nil)
        return .cancel
      }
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

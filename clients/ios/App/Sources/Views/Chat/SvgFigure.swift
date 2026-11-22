import AgnesCore
import SwiftUI
import UIKit
import WebKit

enum SvgPage {
  static let policy = "default-src 'none'; style-src 'unsafe-inline'"

  static func html(_ markup: String, fullScreen: Bool) -> String {
    let viewport =
      fullScreen
      ? "width=device-width,initial-scale=1,minimum-scale=1,maximum-scale=6,user-scalable=yes"
      : "width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no"
    let layout =
      fullScreen
      ? "body{display:flex;align-items:center;justify-content:center;min-height:100vh;padding:16px;box-sizing:border-box}"
      : "body{display:flex;justify-content:center}"
    return """
      <!doctype html><html><head><meta charset="utf-8">\
      <meta http-equiv="Content-Security-Policy" content="\(policy)">\
      <meta name="viewport" content="\(viewport)">\
      <style>html,body{margin:0;padding:0;background:transparent;-webkit-user-select:none;-webkit-touch-callout:none}\
      \(layout)svg{display:block;width:100%;height:auto}</style></head><body>\(markup)</body></html>
      """
  }
}

final class SanitizedSvgCache: @unchecked Sendable {
  static let shared = SanitizedSvgCache()

  private final class Entry {
    let value: SanitizedSvg?
    init(_ value: SanitizedSvg?) { self.value = value }
  }

  private let cache: NSCache<NSString, Entry> = {
    let cache = NSCache<NSString, Entry>()
    cache.countLimit = 60
    return cache
  }()

  func sanitize(_ source: String, mode: SvgSanitizer.Mode = .fence, extraStyle: String = "") -> SanitizedSvg? {
    let key = "\(mode == .diagram ? "d" : "f")|\(extraStyle)|\(source)" as NSString
    if let entry = cache.object(forKey: key) { return entry.value }
    let value = SvgSanitizer.sanitize(source, mode: mode, extraStyle: extraStyle)
    cache.setObject(Entry(value), forKey: key)
    return value
  }
}

struct SvgWebView: UIViewRepresentable {
  let html: String
  let interactive: Bool

  func makeCoordinator() -> Coordinator { Coordinator() }

  func makeUIView(context: Context) -> WKWebView {
    let configuration = WKWebViewConfiguration()
    configuration.defaultWebpagePreferences.allowsContentJavaScript = false
    configuration.websiteDataStore = .nonPersistent()
    configuration.dataDetectorTypes = []
    configuration.allowsInlineMediaPlayback = false
    configuration.mediaTypesRequiringUserActionForPlayback = .all
    let view = WKWebView(frame: .zero, configuration: configuration)
    view.navigationDelegate = context.coordinator
    view.isOpaque = false
    view.backgroundColor = .clear
    view.scrollView.backgroundColor = .clear
    view.allowsLinkPreview = false
    view.allowsBackForwardNavigationGestures = false
    view.isUserInteractionEnabled = interactive
    view.scrollView.isScrollEnabled = interactive
    view.scrollView.bounces = interactive
    view.scrollView.contentInsetAdjustmentBehavior = .never
    view.accessibilityElementsHidden = !interactive
    load(view, coordinator: context.coordinator)
    return view
  }

  func updateUIView(_ view: WKWebView, context: Context) {
    load(view, coordinator: context.coordinator)
  }

  private func load(_ view: WKWebView, coordinator: Coordinator) {
    guard coordinator.loaded != html else { return }
    coordinator.loaded = html
    view.loadHTMLString(html, baseURL: nil)
  }

  @MainActor
  final class Coordinator: NSObject, WKNavigationDelegate {
    var loaded: String?

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction) async
      -> WKNavigationActionPolicy
    {
      let url = navigationAction.request.url
      let local = url == nil || url?.absoluteString == "about:blank"
      return local && navigationAction.navigationType == .other ? .allow : .cancel
    }
  }
}

struct SvgFigure: View {
  let svg: SanitizedSvg
  let source: String
  let label: String
  @State private var fullScreen = false

  var body: some View {
    SvgWebView(html: SvgPage.html(svg.markup, fullScreen: false), interactive: false)
      .aspectRatio(CGFloat(svg.aspectRatio ?? 1.6), contentMode: .fit)
      .frame(maxWidth: svg.width.map { CGFloat($0) } ?? .infinity)
      .frame(maxWidth: .infinity)
      .padding(12)
      .background(RoundedRectangle(cornerRadius: 8).fill(Paper.surfaceMuted))
      .overlay(RoundedRectangle(cornerRadius: 8).stroke(Paper.border))
      .overlay(alignment: .topTrailing) {
        CopyButton(text: source, label: ChatText.copySource)
          .padding(6)
      }
      .contentShape(RoundedRectangle(cornerRadius: 8))
      .onTapGesture { fullScreen = true }
      .contextMenu {
        Button {
          UIPasteboard.general.string = source
        } label: {
          Label(ChatText.copySource, systemImage: "doc.on.doc")
        }
        Button {
          fullScreen = true
        } label: {
          Label(ChatText.expand, systemImage: "arrow.up.left.and.arrow.down.right")
        }
      }
      .accessibilityElement(children: .ignore)
      .accessibilityLabel(label)
      .accessibilityAddTraits([.isImage, .isButton])
      .accessibilityHint(ChatText.expand)
      .accessibilityAction(named: ChatText.copySource) { UIPasteboard.general.string = source }
      .fullScreenCover(isPresented: $fullScreen) {
        SvgFullScreen(svg: svg, source: source, label: label)
      }
  }
}

struct SvgFullScreen: View {
  let svg: SanitizedSvg
  let source: String
  let label: String
  @Environment(\.dismiss) private var dismiss

  var body: some View {
    NavigationStack {
      SvgWebView(html: SvgPage.html(svg.markup, fullScreen: true), interactive: true)
        .background(Paper.surfaceMuted)
        .ignoresSafeArea(edges: .bottom)
        .accessibilityLabel(label)
        .navigationTitle(label)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
          ToolbarItem(placement: .cancellationAction) {
            Button(ChatText.done) { dismiss() }
          }
          ToolbarItem(placement: .primaryAction) {
            CopyButton(text: source, label: ChatText.copySource)
          }
        }
    }
  }
}

struct CopyButton: View {
  let text: String
  let label: String
  @State private var copied = false

  var body: some View {
    Button {
      UIPasteboard.general.string = text
      copied = true
      Task {
        try? await Task.sleep(nanoseconds: 1_500_000_000)
        copied = false
      }
    } label: {
      Image(systemName: copied ? "checkmark" : "doc.on.doc")
        .font(.footnote)
        .foregroundStyle(Paper.textSecondary)
        .frame(width: 28, height: 28)
        .background(Circle().fill(Paper.surface))
        .overlay(Circle().stroke(Paper.border))
    }
    .buttonStyle(.plain)
    .accessibilityLabel(copied ? ChatText.copied : label)
    .sensoryFeedback(.success, trigger: copied) { _, new in new }
  }
}

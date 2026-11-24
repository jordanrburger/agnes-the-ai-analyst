import SwiftUI
import UIKit
import WebKit

struct OfflineReaderPane: View {
  let content: OfflineContent
  let fragment: String?
  let instance: URL
  let onLink: (OfflineLink) -> Void
  @State private var reader = OfflineReader()

  var body: some View {
    ZStack {
      if reader.phase == .failed {
        ListMessage(
          title: nil, message: OfflineText.cannotShow, tone: Paper.dangerInk, actionTitle: PhoneText.tryAgain
        ) {
          reader.close()
          reader = OfflineReader()
          Task { await start() }
        }
      } else if let webView = reader.webView {
        OfflineWebView(webView: webView)
          .opacity(reader.phase == .shown ? 1 : 0)
      }
      if reader.phase == .preparing || reader.phase == .loading { ReaderSkeleton() }
    }
    .task { await start() }
    .onChange(of: fragment) { _, fragment in reader.show(fragment: fragment) }
  }

  private func start() async {
    reader.instance = instance
    reader.onLink = onLink
    await reader.open(content, fragment: fragment)
  }
}

private struct OfflineWebView: UIViewRepresentable {
  let webView: WKWebView

  func makeUIView(context: Context) -> UIView {
    let host = UIView()
    attach(to: host)
    return host
  }

  func updateUIView(_ host: UIView, context: Context) {
    if webView.superview !== host { attach(to: host) }
  }

  private func attach(to host: UIView) {
    webView.frame = host.bounds
    webView.autoresizingMask = [.flexibleWidth, .flexibleHeight]
    host.addSubview(webView)
  }
}

struct OfflineBanner: View {
  let manifest: OfflineManifest
  let pageID: String?
  let offersUpdate: Bool
  let onUpdate: () -> Void

  var body: some View {
    HStack(alignment: .center, spacing: 12) {
      VStack(alignment: .leading, spacing: 2) {
        Text(
          OfflineText.banner(
            version: manifest.document(pageID: pageID)?.version ?? 0, checkedAt: manifest.checkedAt))
        if let gaps = manifest.document(pageID: pageID)?.gaps, !gaps.isEmpty {
          Text(OfflineText.gaps(gaps))
        }
      }
      .font(.footnote)
      .foregroundStyle(Paper.infoInk)
      .frame(maxWidth: .infinity, alignment: .leading)
      .accessibilityElement(children: .combine)
      if offersUpdate {
        Button(OfflineText.update, action: onUpdate)
          .font(.footnote.weight(.semibold))
          .buttonStyle(.bordered)
          .tint(Paper.action)
          .frame(minHeight: 44)
      }
    }
    .padding(.horizontal, 16)
    .padding(.vertical, 6)
    .background(Paper.infoBackground)
  }
}

struct OfflineControl: View {
  @Environment(AppModel.self) private var app
  let artifactID: String
  let origin: String

  var body: some View {
    let copy = app.offline.copy(artifactID, origin: origin)
    let saving = app.offline.activity(artifactID, origin: origin) == .saving
    Menu {
      if let copy {
        Section(status(copy)) {
          if saving {
            Button(OfflineText.stop) { app.offline.stopSaving(artifactID, origin: origin) }
          } else {
            Button(OfflineText.saveAgain) { app.offline.save(artifactID, origin: origin) }
          }
          Button(OfflineText.remove, role: .destructive) { app.offline.remove(artifactID, origin: origin) }
        }
      } else if saving {
        Button(OfflineText.stop) { app.offline.stopSaving(artifactID, origin: origin) }
      } else {
        Section(refusal ?? "") {
          Button(OfflineText.save) { app.offline.save(artifactID, origin: origin) }
        }
      }
    } label: {
      if saving {
        ProgressView().accessibilityLabel(OfflineText.saving)
      } else {
        Image(systemName: symbol(copy)).accessibilityLabel(label(copy))
      }
    }
  }

  private var refusal: String? {
    guard case .refused(let refusal) = app.offline.activity(artifactID, origin: origin) else { return nil }
    return OfflineText.refused(refusal)
  }

  private func symbol(_ copy: OfflineCopy?) -> String {
    guard let copy else { return "arrow.down.circle" }
    if copy.access != .open { return "lock.circle" }
    return copy.manifest.isPartial ? "exclamationmark.arrow.circlepath" : "arrow.down.circle.fill"
  }

  private func label(_ copy: OfflineCopy?) -> String {
    guard let copy else { return OfflineText.save }
    if copy.access != .open { return OfflineText.locked(copy.access) }
    return copy.manifest.isPartial ? OfflineText.partlySaved : OfflineText.saved
  }

  private func status(_ copy: OfflineCopy) -> String {
    metaLine([
      label(copy), OfflineText.size(copy.manifest.size),
      copy.manifest.isPartial ? OfflineText.gaps(copy.manifest.allGaps) : nil, refusal,
    ])
  }
}

struct OfflineRow: View {
  let copy: OfflineCopy

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      KindTile(kind: .page)
      VStack(alignment: .leading, spacing: 3) {
        Text(copy.manifest.facts.title)
          .font(.system(size: 15, weight: .semibold))
          .foregroundStyle(Paper.text)
          .lineLimit(2)
        Text(
          metaLine([
            copy.manifest.isPartial ? OfflineText.partlySaved : nil, OfflineText.size(copy.manifest.size),
            OfflineText.checked(copy.manifest.checkedAt),
          ])
        )
        .font(.system(size: 13))
        .foregroundStyle(Paper.textMuted)
        .lineLimit(2)
        if copy.access != .open {
          Label(OfflineText.locked(copy.access), systemImage: "lock")
            .font(.footnote)
            .foregroundStyle(Paper.warnInk)
        }
      }
      Spacer(minLength: 0)
    }
    .padding(.vertical, 4)
    .accessibilityElement(children: .combine)
  }
}

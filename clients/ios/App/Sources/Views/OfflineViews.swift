import SwiftUI
import UIKit
import WebKit

struct OfflineReaderPane: View {
  let reader: OfflineReader
  let fragment: String?
  let onOpen: () -> Void
  let onRetry: () -> Void

  var body: some View {
    ZStack {
      if reader.phase == .failed || reader.phase == .unsafe {
        ListMessage(
          title: nil, message: reader.phase == .unsafe ? OfflineText.cannotShow : OfflineText.didNotOpen,
          tone: Paper.dangerInk, actionTitle: PhoneText.tryAgain, action: onRetry)
      } else if let webView = reader.webView {
        OfflineWebView(webView: webView)
          .opacity(reader.phase == .shown ? 1 : 0)
      }
      if reader.phase == .preparing || reader.phase == .loading { ReaderSkeleton() }
    }
    .onAppear(perform: onOpen)
    .onChange(of: fragment) { _, fragment in reader.show(fragment: fragment) }
  }

}

struct OfflineOwnerView: UIViewRepresentable {
  let fallback: OfflineFallback

  func makeCoordinator() -> OfflineFallback { fallback }

  func makeUIView(context: Context) -> UIView {
    context.coordinator.hold()
    let view = UIView()
    view.isUserInteractionEnabled = false
    return view
  }

  func updateUIView(_ view: UIView, context: Context) {}

  static func dismantleUIView(_ view: UIView, coordinator: OfflineFallback) { coordinator.release() }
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
  var isList = false

  var body: some View {
    ViewThatFits(in: .horizontal) {
      HStack(alignment: .center, spacing: 12) { content }
      VStack(alignment: .leading, spacing: 6) { content }
    }
    .padding(.horizontal, 16)
    .padding(.vertical, 6)
    .background(Paper.infoBackground)
  }

  @ViewBuilder
  private var content: some View {
      VStack(alignment: .leading, spacing: 2) {
        Text(
          isList
            ? OfflineText.listBanner(manifest.checkedAt)
            : OfflineText.banner(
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
}

struct WaitingCommentsBanner: View {
  let count: Int
  let onOpen: () -> Void

  var body: some View {
    Button(action: onOpen) {
      HStack(spacing: 8) {
        Image(systemName: "text.bubble").accessibilityHidden(true)
        Text(CommentText.waiting(count))
          .frame(maxWidth: .infinity, alignment: .leading)
        Image(systemName: "chevron.forward").font(.caption).accessibilityHidden(true)
      }
      .font(.footnote.weight(.semibold))
      .foregroundStyle(Paper.infoInk)
      .padding(.horizontal, 16)
      .frame(minHeight: 44)
      .background(Paper.infoBackground)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

struct OfflineControl: View {
  @Environment(AppModel.self) private var app
  let artifactID: String
  let origin: String
  var historical = false

  var body: some View {
    let copy = app.offline.copy(artifactID, origin: origin)
    let saving = app.offline.activity(artifactID, origin: origin) == .saving
    Group {
      if let copy {
        Section(status(copy)) {
          if saving {
            Button(OfflineText.stop) { app.offline.stopSaving(artifactID, origin: origin) }
          } else if app.offline.offered(origin) == true, !historical {
            Button(copy.manifest.kind == .automatic ? OfflineText.keep : OfflineText.saveAgain) { app.offline.save(artifactID, origin: origin) }
          }
          Button(OfflineText.remove, role: .destructive) { app.offline.remove(artifactID, origin: origin) }
        }
      } else if saving {
        Button(OfflineText.stop) { app.offline.stopSaving(artifactID, origin: origin) }
      } else if app.offline.offered(origin) == true, historical {
        Text(OfflineText.onlyCurrent)
      } else if app.offline.offered(origin) == true {
        Section(refusal ?? "") {
          Button(OfflineText.save) { app.offline.save(artifactID, origin: origin) }
        }
      }
    }
  }

  private var refusal: String? {
    guard case .refused(let refusal) = app.offline.activity(artifactID, origin: origin) else { return nil }
    return OfflineText.refused(refusal)
  }

  private func status(_ copy: OfflineCopy) -> String {
    metaLine([
      copy.manifest.kind == .automatic ? OfflineText.recentlyRead : nil, OfflineText.state(copy), OfflineText.size(copy.size),
      copy.manifest.isPartial ? OfflineText.gaps(copy.manifest.allGaps) : nil,
      historical ? OfflineText.onlyCurrent : nil, refusal,
    ])
  }
}

struct OfflineMenuLabel: View {
  @Environment(AppModel.self) private var app
  let artifactID: String
  let origin: String?

  var body: some View {
    let copy = origin.flatMap { app.offline.copy(artifactID, origin: $0) }
    let saving = origin.map { app.offline.activity(artifactID, origin: $0) == .saving } ?? false
    if saving {
      ProgressView().accessibilityLabel("\(OfflineText.more), \(OfflineText.saving)")
    } else if let copy, copy.manifest.kind == .manual {
      Image(systemName: symbol(copy))
        .accessibilityLabel("\(OfflineText.more), \(OfflineText.state(copy))")
    } else {
      Image(systemName: "ellipsis").accessibilityLabel(OfflineText.more)
    }
  }

  private func symbol(_ copy: OfflineCopy) -> String {
    if copy.access != .open { return "lock.circle" }
    return copy.manifest.isPartial || copy.outdated ? "arrow.down.circle.dotted" : "arrow.down.circle.fill"
  }
}

struct OfflineRow: View {
  let copy: OfflineCopy
  var activity: OfflineActivity?
  var kept: OfflineKept?
  var waiting = 0
  var space: OfflineSpaceSave?

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      KindTile(kind: .page)
      VStack(alignment: .leading, spacing: 3) {
        Text(copy.manifest.facts.title)
          .font(.subheadline.weight(.semibold))
          .foregroundStyle(Paper.text)
        Text(
          metaLine([
            copy.manifest.index == nil ? nil : PhoneText.space, copy.outdated ? OfflineText.updateAvailable : copy.manifest.isPartial ? OfflineText.partlySaved : nil,
            copy.manifest.index == nil ? OfflineText.size(copy.size) : nil, OfflineText.checked(copy.manifest.checkedAt), kept.map(OfflineText.kept),
          ])
        )
        .font(.footnote)
        .foregroundStyle(Paper.textMuted)
        if copy.access != .open {
          Label(OfflineText.locked(copy.access), systemImage: "lock")
            .font(.footnote)
            .foregroundStyle(Paper.warnInk)
        }
        if waiting > 0 {
          Label(CommentText.waiting(waiting), systemImage: "text.bubble")
            .font(.footnote)
            .foregroundStyle(Paper.textSecondary)
        }
        OfflineRowNote(activity: activity)
        OfflineSpaceNote(space: space)
      }
      Spacer(minLength: 0)
    }
    .padding(.vertical, 4)
    .accessibilityElement(children: .combine)
  }
}

struct OfflineSpaceNote: View {
  let space: OfflineSpaceSave?

  var body: some View {
    if let space {
      Text(OfflineText.spaceRow(space))
        .font(.footnote)
        .foregroundStyle(Paper.textMuted)
        .fixedSize(horizontal: false, vertical: true)
    }
  }
}

struct OfflineSpaceBanner: View {
  @Environment(AppModel.self) private var app
  let spaceID: String
  let origin: String
  @State private var listing = false

  var body: some View {
    if let save = app.offline.spaceSave(spaceID, origin: origin) {
      VStack(alignment: .leading, spacing: 6) {
        HStack(spacing: 8) {
          if save.isRunning { ProgressView().controlSize(.small).accessibilityHidden(true) }
          Text(OfflineText.space(save))
            .frame(maxWidth: .infinity, alignment: .leading)
            .fixedSize(horizontal: false, vertical: true)
        }
        ViewThatFits(in: .horizontal) {
          HStack(spacing: 8) { buttons(save) }
          VStack(alignment: .leading, spacing: 8) { buttons(save) }
        }
        .tint(Paper.action)
      }
      .font(.footnote)
      .foregroundStyle(Paper.infoInk)
      .padding(.horizontal, 16)
      .padding(.vertical, 8)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(Paper.infoBackground)
      .sheet(isPresented: $listing) { OfflineExcludedList(save: save) }
    }
  }

  @ViewBuilder
  private func buttons(_ save: OfflineSpaceSave) -> some View {
    Group {
      switch save.phase {
      case .running:
        Button(OfflineText.stopSpace) { app.offline.stopSpace(spaceID, origin: origin) }
      case .asking(let question):
        Button(OfflineText.continueSaving) { app.offline.saveSpace(spaceID, origin: origin, accepting: question) }
        Button(OfflineText.notNow) { app.offline.dismissSpace(spaceID, origin: origin) }
      case .stopped:
        Button(OfflineText.saveRest) { app.offline.saveSpace(spaceID, origin: origin) }
        excluded(save)
        Button(CommentText.done) { app.offline.dismissSpace(spaceID, origin: origin) }
      case .finished:
        excluded(save)
        Button(CommentText.done) { app.offline.dismissSpace(spaceID, origin: origin) }
      }
    }
    .buttonStyle(.bordered)
    .frame(minHeight: 44)
  }

  @ViewBuilder
  private func excluded(_ save: OfflineSpaceSave) -> some View {
    if !save.excluded.isEmpty || save.index?.more == true {
      Button(OfflineText.whatIsNotSaved) { listing = true }
    }
  }
}

private struct OfflineExcludedList: View {
  @Environment(\.dismiss) private var dismiss
  let save: OfflineSpaceSave

  var body: some View {
    NavigationStack {
      List {
        ForEach(save.excluded, id: \.item.id) { entry in
          VStack(alignment: .leading, spacing: 3) {
            Text(entry.item.title).font(.subheadline.weight(.semibold)).foregroundStyle(Paper.text)
            Text(OfflineText.reason(entry.item, entry.reason)).font(.footnote).foregroundStyle(Paper.textSecondary)
          }
          .padding(.vertical, 4)
          .accessibilityElement(children: .combine)
          .listRowBackground(Paper.surface)
        }
        if save.index?.more == true {
          Text(OfflineText.onlyFirst).font(.footnote).foregroundStyle(Paper.textSecondary)
            .listRowBackground(Paper.surface)
        }
      }
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .navigationTitle(OfflineText.whatIsNotSaved)
      .navigationBarTitleDisplayMode(.inline)
      .toolbar { Button(CommentText.done) { dismiss() } }
    }
    .presentationDetents([.medium, .large])
  }
}

struct OfflineSpaceControl: View {
  @Environment(AppModel.self) private var app
  let spaceID: String
  let origin: String

  var body: some View {
    let copy = app.offline.copy(spaceID, origin: origin)
    let members = app.offline.savedMembers(spaceID, origin: origin).count
    Section(copy.map(OfflineText.state) ?? "") {
      if app.offline.spaceSave(spaceID, origin: origin)?.isRunning == true {
        Button(OfflineText.stop) { app.offline.stopSpace(spaceID, origin: origin) }
      } else if app.offline.offered(origin) == true {
        Button(copy == nil ? OfflineText.saveSpace : OfflineText.saveAgain) {
          app.offline.saveSpace(spaceID, origin: origin)
        }
      }
      if copy != nil {
        Button(OfflineText.removeList, role: .destructive) {
          app.offline.removeSpace(spaceID, origin: origin, members: false)
        }
        if members > 0 {
          Button(OfflineText.removeListAndMembers(members), role: .destructive) {
            app.offline.removeSpace(spaceID, origin: origin, members: true)
          }
        }
      }
    }
  }
}

struct OfflineRowNote: View {
  let activity: OfflineActivity?

  var body: some View {
    switch activity {
    case .saving:
      HStack(spacing: 6) {
        ProgressView().controlSize(.mini).accessibilityHidden(true)
        Text(OfflineText.saving)
      }
      .font(.footnote)
      .foregroundStyle(Paper.textMuted)
    case .refused(let refusal):
      Text(OfflineText.refused(refusal))
        .font(.footnote)
        .foregroundStyle(Paper.warnInk)
        .fixedSize(horizontal: false, vertical: true)
    case nil:
      EmptyView()
    }
  }
}

struct OfflineMark: View {
  let copy: OfflineCopy

  var body: some View {
    Image(systemName: symbol)
      .font(.footnote)
      .foregroundStyle(Paper.textMuted)
      .accessibilityLabel(label)
  }

  private var symbol: String {
    if copy.access != .open { return "lock.circle" }
    if copy.manifest.isPartial || copy.outdated { return "arrow.down.circle.dotted" }
    return copy.manifest.kind == .manual ? "arrow.down.circle.fill" : "arrow.down.circle"
  }

  private var label: String {
    copy.manifest.kind == .automatic && copy.access == .open && !copy.outdated && !copy.manifest.isPartial
      ? OfflineText.recentSaved : OfflineText.state(copy)
  }
}

enum OfflineRowAction: Hashable {
  case save
  case keep
  case stop
  case remove

  static func available(_ copy: OfflineCopy?, saving: Bool, offered: Bool?) -> [OfflineRowAction] {
    if saving { return [.stop] }
    switch copy?.manifest.kind {
    case .manual: return [.remove]
    case .automatic: return offered == false ? [.remove] : [.keep, .remove]
    case nil: return offered == false ? [] : [.save]
    }
  }

  var title: String {
    switch self {
    case .save: OfflineText.save
    case .keep: OfflineText.keep
    case .stop: OfflineText.stop
    case .remove: OfflineText.remove
    }
  }

  var symbol: String {
    switch self {
    case .save, .keep: "arrow.down.circle"
    case .stop: "stop.circle"
    case .remove: "trash"
    }
  }
}

struct OfflineRowActions: ViewModifier {
  @Environment(AppModel.self) private var app
  let artifactID: String
  let origin: String
  let edge: HorizontalEdge
  @Binding var removing: String?

  func body(content: Content) -> some View {
    let copy = app.offline.copy(artifactID, origin: origin)
    let saving = app.offline.activity(artifactID, origin: origin) == .saving
    let actions = OfflineRowAction.available(copy, saving: saving, offered: app.offline.offered(origin))
    let asks = copy?.manifest.kind == .manual
    content
      .swipeActions(edge: edge, allowsFullSwipe: true) {
        ForEach(edge == .leading ? Array(actions.prefix(1)) : actions.reversed(), id: \.self) { action in
          button(action, asks: asks)
        }
      }
      .confirmationDialog(
        OfflineText.removeTitle(copy?.manifest.facts.title ?? ""),
        isPresented: Binding(get: { removing == artifactID }, set: { if !$0, removing == artifactID { removing = nil } }),
        titleVisibility: .visible
      ) {
        Button(OfflineText.remove, role: .destructive) { app.offline.remove(artifactID, origin: origin) }
        Button(PhoneText.cancel, role: .cancel) {}
      } message: {
        Text(OfflineText.removeMessage)
      }
      .contextMenu {
        ForEach(actions, id: \.self) { action in button(action, asks: asks).tint(nil) }
      }
  }

  private func button(_ action: OfflineRowAction, asks: Bool) -> some View {
    Button(role: action == .remove && !asks ? .destructive : nil) {
      perform(action, asks: asks)
    } label: {
      Label(action.title, systemImage: action.symbol)
    }
    .tint(action == .remove ? Paper.dangerInk : Paper.actionFill)
  }

  private func perform(_ action: OfflineRowAction, asks: Bool) {
    switch action {
    case .save, .keep: app.offline.save(artifactID, origin: origin, asking: true)
    case .stop: app.offline.stopSaving(artifactID, origin: origin)
    case .remove: if asks { removing = artifactID } else { app.offline.remove(artifactID, origin: origin) }
    }
  }
}

extension View {
  func offlineRowActions(
    _ artifactID: String, origin: String, edge: HorizontalEdge, removing: Binding<String?>
  ) -> some View {
    modifier(OfflineRowActions(artifactID: artifactID, origin: origin, edge: edge, removing: removing))
  }
}

enum OfflineLinkQuestion {
  @MainActor
  static func controller(_ url: URL, answer: @escaping @MainActor (Bool) -> Void) -> UIViewController {
    let host = UIHostingController(rootView: OfflineLinkSheet(url: url, answer: answer))
    host.modalPresentationStyle = .pageSheet
    host.sheetPresentationController?.detents = [.medium(), .large()]
    host.sheetPresentationController?.prefersGrabberVisible = true
    host.view.backgroundColor = UIColor(Paper.canvas)
    return host
  }
}

struct OfflineLinkSheet: View {
  @Environment(\.dismiss) private var dismiss
  let url: URL
  let answer: @MainActor (Bool) -> Void
  @State private var opens = false

  var body: some View {
    VStack(alignment: .leading, spacing: 16) {
      Text(PhoneText.openDestination(ArtifactReading.destination(url)))
        .font(.headline)
        .foregroundStyle(Paper.text)
        .accessibilityAddTraits(.isHeader)
      ScrollView {
        Text(verbatim: url.absoluteString)
          .font(.footnote.monospaced())
          .foregroundStyle(Paper.textSecondary)
          .frame(maxWidth: .infinity, alignment: .leading)
      }
      HStack(spacing: 12) {
        Button(PhoneText.cancel, role: .cancel) { dismiss() }
          .frame(maxWidth: .infinity, minHeight: 44)
        Button(PhoneText.open) {
          opens = true
          dismiss()
        }
        .buttonStyle(.borderedProminent)
        .tint(Paper.actionFill)
        .foregroundStyle(Paper.actionInk)
        .frame(maxWidth: .infinity, minHeight: 44)
      }
    }
    .padding(24)
    .background(Paper.canvas)
    .onDisappear { answer(opens) }
  }
}

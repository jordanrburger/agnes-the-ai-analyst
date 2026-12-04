import AgnesCore
import SwiftUI
import UIKit

struct NeedsYouView: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  var revision: Int? = nil
  var onClose: (() -> Void)? = nil
  @State private var path: [ScreenRoute] = []
  @State private var opener = ArtifactLinkOpener()
  @State private var confirmingSignOut = false
  @State private var signingOut = false
  @Environment(\.horizontalSizeClass) private var sizeClass

  var body: some View {
    let model = app.needsYou
    ListDetailView(
      path: $path, firstRow: model.items.first?.id, emptyText: PhoneText.pickNeedsYou, emptySymbol: "bell"
    ) {
      List {
        OtherServersSection()
        content(model)
      }
      .listStyle(.insetGrouped)
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .navigationTitle(PhoneText.needsYouTitle)
      .serverBanner(shown: model.phase == .loaded)
      .refreshable { await app.refreshNeedsYou() }
      .onServerReturn(visible: app.tab == .home) { Task { await app.refreshNeedsYou() } }
      .task { await app.refreshNeedsYou() }
      .toolbar {
        if let onClose {
          ToolbarItem(placement: .topBarLeading) {
            Button(action: onClose) {
              Label(PhoneText.homeTitle, systemImage: "chevron.backward")
                .labelStyle(.titleAndIcon)
            }
          }
        }
        AccountToolbar(session: session, confirmingSignOut: $confirmingSignOut, signingOut: signingOut)
      }
      .overlay(alignment: .top) {
        if opener.resolving { ResolvingBadge() }
      }
      .floatingAgnes()
    } detail: { route in
      if let api = app.api, case .artifact(let artifact) = route {
        ArtifactScreen(route: artifact, api: api)
      }
    }
    .environment(\.pushArtifact) { route in path.append(.artifact(route)) }
    .tint(Paper.action)
    .signOutConfirmation(isPresented: $confirmingSignOut, signingOut: $signingOut)
    .onAppear { app.setNeedsYouListShowing(listShowing, revision: revision) }
    .onChange(of: app.needsYouRequests) { _, _ in path = [] }
    .onChange(of: listShowing) { _, showing in
      app.setNeedsYouListShowing(showing, revision: revision)
      if showing { Task { await app.needsYouListShownAgain(afterSheet: false) } }
    }
    .onChange(of: path.first) { _, _ in
      if sizeClass == .regular { Task { await app.needsYouListShownAgain(afterSheet: false) } }
    }
    .onChange(of: app.push.explainerVisible) { _, visible in
      if !visible { Task { await app.needsYouListShownAgain(afterSheet: true) } }
    }
    .onDisappear {
      app.setNeedsYouListShowing(false, revision: revision)
      opener.cancel()
    }
  }

  private var listShowing: Bool {
    sizeClass == .regular || path.isEmpty
  }

  @ViewBuilder
  private func content(_ model: NeedsYouModel) -> some View {
    switch model.phase {
    case .loading:
      ForEach(0..<4, id: \.self) { _ in
        SkeletonRow().listRowBackground(Paper.surface)
      }
    case .failed(let message):
      LoadFailure(message: message) { Task { await app.refreshNeedsYou() } }
      .listRowBackground(Color.clear)
    case .loaded:
      if model.items.isEmpty {
        ListMessage(title: PhoneText.needsYouEmptyTitle, message: PhoneText.needsYouEmptyBody)
          .listRowBackground(Color.clear)
      } else {
        ForEach(model.items) { item in
          Button {
            act(on: item)
          } label: {
            NeedsYouRowView(item: item, external: opensInSafari(item), isNew: model.isNew(item)).keepsListPlace(item.id)
          }
          .listRowBackground(Paper.surface)
          .onAppear {
            if item.id == model.items.last?.id { Task { await app.loadMoreNeedsYou() } }
          }
        }
        if model.loadingMore {
          SkeletonRow().listRowBackground(Paper.surface)
        }
      }
    }
  }

  private func opensInSafari(_ item: NeedsYouItem) -> Bool {
    NeedsYouOpening.opensInSafari(item, app: app)
  }

  private func act(on item: NeedsYouItem) {
    NeedsYouOpening.act(on: item, app: app, opener: opener) { route in path = [.artifact(route)] }
  }
}

@MainActor
enum NeedsYouOpening {
  static func opensInSafari(_ item: NeedsYouItem, app: AppModel) -> Bool {
    guard let api = app.api else { return true }
    if case .web = NeedsYouAction.of(item, api: api, classify: { app.linkTarget(for: $0)?.link }) { return true }
    return false
  }

  static func act(
    on item: NeedsYouItem, app: AppModel, opener: ArtifactLinkOpener, show: @escaping (ArtifactRoute) -> Void
  ) {
    guard let api = app.api else { return }
    switch NeedsYouAction.of(item, api: api, classify: { app.linkTarget(for: $0)?.link }) {
    case .artifact(_, let url):
      opener.open(url, app: app, push: show)
    case .web(let url):
      HandOffs.shared.open(url)
    case .conversation(let sessionID, let requestID):
      let webURL = item.url.flatMap(api.resolve)
      Task { await app.openConversation(sessionID: sessionID, requestID: requestID, webURL: webURL) }
    case .unavailable:
      return
    }
  }
}

struct OtherServersSection: View {
  @Environment(AppModel.self) private var app

  var body: some View {
    let others = app.otherServersWithNew
    if !others.isEmpty {
      Section {
        ForEach(others, id: \.account.origin) { other in
          Button {
            app.select(other.account.origin)
          } label: {
            HStack(spacing: 12) {
              Image(systemName: "server.rack")
                .foregroundStyle(Paper.action)
                .accessibilityHidden(true)
              Text(PhoneText.newOnServer(other.count, host: other.account.session.displayHost))
                .font(.system(size: 15, weight: .semibold))
                .foregroundStyle(Paper.text)
              Spacer(minLength: 8)
              Image(systemName: "chevron.right")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(Paper.textMuted)
                .accessibilityHidden(true)
            }
            .contentShape(Rectangle())
          }
          .accessibilityHint(PhoneText.switchesServer)
          .listRowBackground(Paper.surface)
        }
      }
    }
  }
}

struct NeedsYouRowView: View {
  let item: NeedsYouItem
  let external: Bool
  var isNew = false
  var compact = false

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      Image(systemName: symbol)
        .font(.system(size: 17, weight: .regular))
        .foregroundStyle(Paper.warnInk)
        .frame(width: 36, height: 36)
        .background(Circle().fill(Paper.warnBackground))
        .overlay(alignment: .topTrailing) {
          if isNew {
            Circle()
              .fill(Paper.action)
              .frame(width: 10, height: 10)
              .overlay(Circle().stroke(Paper.surface, lineWidth: 2))
          }
        }
        .accessibilityHidden(true)
      VStack(alignment: .leading, spacing: 3) {
        Text(item.title)
          .font(.system(size: 15, weight: .semibold))
          .foregroundStyle(Paper.text)
          .lineLimit(2)
        if let body = item.body {
          Text(body)
            .font(.footnote)
            .foregroundStyle(Paper.textSecondary)
            .lineLimit(compact ? 1 : 3)
        }
        Text(metaLine(compact ? [kindLabel, RelativeStamp.text(item.createdAt)] : [kindLabel, item.reason, RelativeStamp.text(item.createdAt)]))
          .font(.system(size: 13))
          .foregroundStyle(Paper.textMuted)
          .lineLimit(1)
      }
      Spacer(minLength: 0)
      if external {
        Image(systemName: "arrow.up.right")
          .font(.footnote.weight(.semibold))
          .foregroundStyle(Paper.textMuted)
          .accessibilityHidden(true)
      }
    }
    .padding(.vertical, 4)
    .contentShape(Rectangle())
    .accessibilityElement(children: .combine)
    .accessibilityValue(isNew ? PhoneText.newItem : "")
    .accessibilityHint(external ? PhoneText.appOpensInSafari : "")
  }

  private var kindLabel: String? {
    switch item.kind {
    case NeedsYouItem.chatApprovalKind: PhoneText.needsYouChatApproval
    case NeedsYouItem.chatQuestionKind: PhoneText.needsYouChatQuestion
    default: nil
    }
  }

  private var symbol: String {
    switch item.kind {
    case NeedsYouItem.questionKind, NeedsYouItem.chatQuestionKind: "questionmark.bubble"
    case NeedsYouItem.chatApprovalKind: "hand.raised"
    case "workflow_approval": "checkmark.seal"
    case "workflow_task", "workflow_consent_request": "flowchart"
    case let kind where kind.hasPrefix("artifact_"): "doc.text"
    default: "bell"
    }
  }
}

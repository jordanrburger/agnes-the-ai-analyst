import AgnesCore
import Observation
import SwiftUI
import UIKit

@MainActor
@Observable
final class CoverLoader {
  private(set) var round = 0
  @ObservationIgnored private let api: AgnesAPI
  @ObservationIgnored private let fetch: (String) async throws -> Data
  @ObservationIgnored private let cache = NSCache<NSString, UIImage>()
  @ObservationIgnored private var failed: Set<String> = []

  init(api: AgnesAPI, fetch: ((String) async throws -> Data)? = nil) {
    self.api = api
    self.fetch = fetch ?? { try await api.imageData($0) }
    cache.countLimit = 200
  }

  func serverReturned() {
    failed = []
    round += 1
  }

  func cached(_ raw: String) -> UIImage? {
    cache.object(forKey: raw as NSString)
  }

  func load(_ raw: String) async -> UIImage? {
    if let image = cached(raw) { return image }
    guard !failed.contains(raw), api.isOnInstance(raw) else { return nil }
    let round = round
    guard let data = try? await fetch(raw), let image = UIImage(data: data) else {
      if !Task.isCancelled, round == self.round { failed.insert(raw) }
      return nil
    }
    cache.setObject(image, forKey: raw as NSString)
    return image
  }
}

enum ItemKind {
  case page
  case app
  case space

  var symbol: String {
    switch self {
    case .page: "doc.text"
    case .app: "square.grid.2x2"
    case .space: "rectangle.stack"
    }
  }

  var soft: Color {
    switch self {
    case .page, .space: Paper.kindPageSoft
    case .app: Paper.kindAppSoft
    }
  }

  var mark: Color {
    switch self {
    case .page, .space: Paper.kindPageMark
    case .app: Paper.kindAppMark
    }
  }
}

enum TileShape {
  static let width: CGFloat = 64
  static let height: CGFloat = 40
  static let radius: CGFloat = 12
  static var shape: RoundedRectangle { RoundedRectangle(cornerRadius: radius, style: .continuous) }
}

struct KindTile: View {
  let kind: ItemKind

  var body: some View {
    TileShape.shape
      .fill(kind.soft)
      .frame(width: TileShape.width, height: TileShape.height)
      .overlay {
        Image(systemName: kind.symbol)
          .font(.system(size: 18, weight: .regular))
          .foregroundStyle(kind.mark)
      }
      .accessibilityHidden(true)
  }
}

private struct CoverKey: Equatable {
  let url: String?
  let round: Int?
}

struct CoverTile: View {
  let loader: CoverLoader?
  let coverURL: String?
  let kind: ItemKind
  @State private var image: UIImage?

  var body: some View {
    Group {
      if let image {
        Image(uiImage: image)
          .resizable()
          .aspectRatio(contentMode: .fill)
          .frame(width: TileShape.width, height: TileShape.height)
          .clipShape(TileShape.shape)
          .overlay {
            TileShape.shape.strokeBorder(Paper.border, lineWidth: 1)
          }
          .accessibilityHidden(true)
      } else {
        KindTile(kind: kind)
      }
    }
    .task(id: CoverKey(url: coverURL, round: loader?.round)) {
      guard let coverURL, let loader else {
        image = nil
        return
      }
      image = loader.cached(coverURL)
      guard image == nil else { return }
      let loaded = await loader.load(coverURL)
      if !Task.isCancelled { image = loaded }
    }
  }
}

struct SearchProgressRow: View {
  var body: some View {
    HStack(spacing: 8) {
      ProgressView().controlSize(.small)
      Text(PhoneText.searching)
        .font(.footnote)
        .foregroundStyle(Paper.textMuted)
    }
    .frame(maxWidth: .infinity)
    .accessibilityElement(children: .combine)
  }
}

struct SkeletonRow: View {
  var body: some View {
    HStack(spacing: 12) {
      TileShape.shape
        .fill(Paper.surfaceSunken)
        .frame(width: TileShape.width, height: TileShape.height)
      VStack(alignment: .leading, spacing: 8) {
        Capsule().fill(Paper.surfaceSunken).frame(height: 12).frame(maxWidth: 220)
        Capsule().fill(Paper.surfaceSunken).frame(width: 120, height: 10)
      }
      Spacer(minLength: 0)
    }
    .padding(.vertical, 6)
    .accessibilityHidden(true)
  }
}

struct ListMessage: View {
  let title: String?
  let message: String
  var tone: Color = Paper.textMuted
  var actionTitle: String?
  var action: (() -> Void)?

  var body: some View {
    VStack(spacing: 10) {
      if let title {
        Text(title)
          .font(.title3.weight(.semibold))
          .foregroundStyle(Paper.text)
      }
      Text(message)
        .font(.subheadline)
        .foregroundStyle(tone)
        .multilineTextAlignment(.center)
      if let actionTitle, let action {
        Button(actionTitle, action: action)
          .buttonStyle(.bordered)
          .tint(Paper.action)
      }
    }
    .padding(24)
    .frame(maxWidth: .infinity)
  }
}

struct ScopePicker: View {
  @Binding var scope: ListScope

  var body: some View {
    Picker(PhoneText.scopePicker, selection: $scope) {
      ForEach(ListScope.allCases) { scope in
        Text(scope.title).tag(scope)
      }
    }
    .pickerStyle(.segmented)
  }
}

struct AccountToolbar: ToolbarContent {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  @Binding var confirmingSignOut: Bool
  let signingOut: Bool

  var body: some ToolbarContent {
    ToolbarItem(placement: .topBarTrailing) {
      Menu {
        Section(session.email) {
          Text(session.displayHost)
        }
        Section(PhoneText.servers) {
          ForEach(app.accounts) { account in
            Button {
              app.select(account.origin)
            } label: {
              Label(
                PhoneText.serverTitle(account.session.displayHost, newCount: app.shownCounts[account.origin]),
                systemImage: account.origin == session.origin ? "checkmark" : "server.rack")
            }
          }
          Button {
            app.beginAddingServer()
          } label: {
            Label(PhoneText.addServer, systemImage: "plus")
          }
        }
        if app.push.showsAlertLevel(origin: session.origin) {
          Picker(
            selection: Binding(
              get: { app.push.alertLevel(origin: session.origin) },
              set: { app.push.setAlertLevel($0, origin: session.origin) })
          ) {
            Text(PhoneText.alertEverything).tag(AlertLevel.everything)
            Text(PhoneText.alertNeedsYou).tag(AlertLevel.needsYou)
          } label: {
            Label(PhoneText.notifications, systemImage: "bell")
          }
          .pickerStyle(.menu)
        }
        if app.push.canEnable {
          Button(PhoneText.enableNotifications) {
            Task { await app.push.enableNotifications() }
          }
        }
        Button(
          app.accounts.count > 1 ? PhoneText.signOutOf(session.displayHost) : PhoneText.signOut, role: .destructive
        ) { confirmingSignOut = true }
      } label: {
        Image(systemName: "person.crop.circle")
          .accessibilityLabel(PhoneText.account)
      }
      .disabled(signingOut)
    }
  }
}

struct SignOutConfirmation: ViewModifier {
  @Environment(AppModel.self) private var app
  @Binding var confirming: Bool
  @Binding var signingOut: Bool

  private var title: String {
    guard app.accounts.count > 1, let session = app.session else { return PhoneText.signOutConfirm }
    return PhoneText.signOutServerConfirm(session.displayHost)
  }

  func body(content: Content) -> some View {
    content.confirmationDialog(title, isPresented: $confirming, titleVisibility: .visible) {
      Button(PhoneText.signOut, role: .destructive) {
        signingOut = true
        Task {
          await app.signOut()
          signingOut = false
        }
      }
      Button(PhoneText.cancel, role: .cancel) {}
    } message: {
      if waiting > 0 { Text(CommentText.signOutRemoves(waiting)) }
    }
  }

  private var waiting: Int {
    guard confirming, let session = app.session else { return 0 }
    return app.commentDrafts.scope(for: session).waiting.count
  }
}

extension View {
  func signOutConfirmation(isPresented: Binding<Bool>, signingOut: Binding<Bool>) -> some View {
    modifier(SignOutConfirmation(confirming: isPresented, signingOut: signingOut))
  }
}

func metaLine(_ parts: [String?]) -> String {
  parts.compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " · ")
}

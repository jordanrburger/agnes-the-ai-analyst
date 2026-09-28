import SwiftUI

/// The rail's user card + menu (spec 3.1 item 7): the web's menu with the
/// same conditional rules, then the desktop-specific block.
struct UserMenuView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  @State private var isSignOutConfirmationPresented = false

  var body: some View {
    let identity = account.identity
    let brand = identity?.brand.name ?? Vocabulary.brandDefaultName

    Menu {
      Button(Vocabulary.menuProfile) { open(Vocabulary.Path.profile) }
      if identity?.features.passwordAuth == true {
        Button(Vocabulary.menuChangePassword) { open(Vocabulary.Path.changePassword) }
      }
      Button(Vocabulary.menuMyConnections) { open(Vocabulary.Path.connections) }
      Button(Vocabulary.menuMyActivity) { open(Vocabulary.Path.activity) }
      if identity?.features.canNews == true {
        Button(Vocabulary.menuNews) { open(Vocabulary.Path.news) }
      }
      Divider()
      Button(Vocabulary.menuHowAgnesWorks(brand: brand)) { open(Vocabulary.Path.howItWorks) }
      Divider()
      Button(Vocabulary.desktopSettings) { app.isDesktopSettingsPresented = true }
      Button(Vocabulary.accountSignOut) { isSignOutConfirmationPresented = true }
    } label: {
      HStack(spacing: AgnesTheme.compactSpacing) {
        Text(identity?.initials ?? "")
          .font(.caption.weight(.bold))
          .frame(width: 24, height: 24)
          .background(AgnesTheme.actionTint, in: Circle())
        if !app.isRailCollapsed {
          Text(identity?.name ?? Vocabulary.accountSignedOutShort)
            .font(AgnesTheme.font(size: 13, weight: .medium, relativeTo: .body))
            .lineLimit(1)
          if identity?.adminElevated == true {
            Text(Vocabulary.accountAdminTag)
              .font(.caption2)
              .padding(.horizontal, 6)
              .background(AgnesTheme.surfaceMuted, in: Capsule())
          }
        }
      }
    }
    .menuStyle(.borderlessButton)
    .confirmationDialog(
      Vocabulary.accountSignOut,
      isPresented: $isSignOutConfirmationPresented
    ) {
      Button(Vocabulary.accountSignOut, role: .destructive) {
        guard let executable = app.executableURL else { return }
        Task { await account.signOut(executable: executable) }
      }
      Button(Vocabulary.commonCancel, role: .cancel) {}
    } message: {
      Text(Vocabulary.accountSignOutConfirmation)
    }
  }

  private func open(_ path: String) {
    WebLinkOpener.open(webUrl: account.webUrl, path: path)
  }
}

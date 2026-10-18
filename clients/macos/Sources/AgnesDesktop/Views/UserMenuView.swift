import SwiftUI

struct UserMenuView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  @State private var isSignOutConfirmationPresented = false

  var body: some View {
    let identity = account.identity

    Menu {
      if let identity {
        Section {
          Text(identity.name.isEmpty ? identity.email : identity.name)
          if !identity.name.isEmpty {
            Text(identity.email)
          }
        }
      }
      ForEach(Array(RailLayout.accountMenu(for: identity).enumerated()), id: \.offset) { _, group in
        Section {
          ForEach(group) { item in
            Button(item.title) { open(item.path) }
          }
        }
      }
      Section {
        Button(Vocabulary.desktopMenuSettings) { app.isDesktopSettingsPresented = true }
        Button(Vocabulary.accountSignOut) { isSignOutConfirmationPresented = true }
      }
    } label: {
      HStack(spacing: AgnesTheme.compactSpacing) {
        Text(identity?.initials ?? "")
          .font(AgnesTheme.font(size: 11, weight: .bold))
          .foregroundStyle(AgnesTheme.selectedInk)
          .frame(width: 26, height: 26)
          .background(AgnesTheme.actionTint, in: Circle())
        if !app.isRailCollapsed {
          Text(identity?.name ?? Vocabulary.accountSignedOutShort)
            .font(AgnesTheme.railRowFont)
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(1)
          Spacer(minLength: 0)
        }
      }
      .frame(minHeight: AgnesTheme.railRowHeight)
    }
    .menuStyle(.borderlessButton)
    .menuIndicator(.hidden)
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

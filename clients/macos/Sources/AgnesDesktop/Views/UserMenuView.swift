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
          .font(AgnesTheme.font(size: 10, weight: .semibold))
          .foregroundStyle(AgnesTheme.textSecondary)
          .frame(width: 24, height: 24)
          .background(AgnesTheme.surfaceSunken, in: Circle())
        if !app.isRailCollapsed {
          Text(identity?.name ?? Vocabulary.accountSignedOutShort)
            .font(AgnesTheme.railRowFont)
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(1)
          Spacer(minLength: 0)
          Image(systemName: "chevron.down")
            .font(AgnesTheme.font(size: 10, weight: .semibold))
            .foregroundStyle(AgnesTheme.textMuted)
        }
      }
      .padding(.horizontal, AgnesTheme.compactSpacing)
      .frame(maxWidth: .infinity, minHeight: AgnesTheme.railRowHeight + 6, alignment: .leading)
      .contentShape(Rectangle())
      .agnesRowHighlight(isSelected: false)
    }
    .menuStyle(.button)
    .buttonStyle(.plain)
    .menuIndicator(.hidden)
    .fixedSize(horizontal: false, vertical: true)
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

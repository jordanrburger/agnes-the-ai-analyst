import AgnesCore
import SwiftUI

struct UserMenuView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  @State private var isSignOutConfirmationPresented = false

  var body: some View {
    let identity = account.identity
    let state = account.state

    Menu {
      if let title = state.title {
        Section {
          Text(title)
          if let detail = state.detail {
            Text(detail)
          }
        }
      }
      if let identity {
        Section {
          Text(identity.name.isEmpty ? identity.email : identity.name)
          if !identity.name.isEmpty {
            Text(identity.email)
          }
        }
        ForEach(Array(RailLayout.accountMenu(for: identity).enumerated()), id: \.offset) {
          _, group in
          Section {
            ForEach(group) { item in
              Button(item.title) { open(item.path) }
            }
          }
        }
      } else if state.title == nil {
        Section {
          Text(state.label)
        }
      }
      Section {
        ForEach(state.actions.filter { $0 != .signOut }, id: \.self) { action in
          Button(title(for: action)) { perform(action) }
            .disabled((app.executableURL == nil && action == .signIn) || account.isBusy)
        }
        Button(Vocabulary.desktopMenuSettings) { app.isDesktopSettingsPresented = true }
        if state.actions.contains(.signOut) {
          Button(Vocabulary.accountSignOut) { isSignOutConfirmationPresented = true }
        }
      }
    } label: {
      HStack(spacing: AgnesTheme.compactSpacing) {
        Text(identity?.initials ?? "")
          .font(AgnesTheme.font(size: 10, weight: .semibold))
          .foregroundStyle(AgnesTheme.textSecondary)
          .frame(width: 24, height: 24)
          .background(AgnesTheme.surfaceSunken, in: Circle())
        if !app.isRailCollapsed {
          Text(state.title == nil ? (identity?.name ?? state.label) : state.label)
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

  private func title(for action: AccountAction) -> String {
    switch action {
    case .signIn: Vocabulary.accountSignIn
    case .signOut: Vocabulary.accountSignOut
    case .retry: Vocabulary.desktopRetry
    }
  }

  private func perform(_ action: AccountAction) {
    switch action {
    case .signIn:
      guard let executable = app.executableURL else { return }
      Task { await account.signIn(executable: executable) }
    case .signOut:
      isSignOutConfirmationPresented = true
    case .retry:
      let executable = app.executableURL
      Task { await account.retry(executable: executable) }
    }
  }

  private func open(_ path: String) {
    WebLinkOpener.open(webUrl: account.webUrl, path: path)
  }
}

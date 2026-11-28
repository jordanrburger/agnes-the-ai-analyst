import AgnesCore
import SwiftUI

struct ServerSwitcherMenu<Label: View>: View {
  @ObservedObject var account: AccountModel
  let executable: URL?
  @Binding var isAddingServer: Bool
  @ViewBuilder let label: () -> Label

  var body: some View {
    Menu {
      ForEach(account.servers) { server in
        if server.needsSignIn {
          Button(Vocabulary.desktopServersSignInAgain(host: server.host)) {
            guard let executable else { return }
            Task { await account.signInAgain(profile: server.profile, executable: executable) }
          }
        } else {
          Toggle(
            isOn: Binding(
              get: { server.isActive },
              set: { chosen in
                guard chosen, let executable else { return }
                Task { await account.switchProfile(to: server.profile, executable: executable) }
              })
          ) {
            Text(Self.title(for: server, among: account.servers))
          }
        }
      }
      Divider()
      Button(Vocabulary.desktopServersAdd) { isAddingServer = true }
      if let host = account.activeServerHost, account.state.actions.contains(.signOut) {
        Button(Vocabulary.desktopServersSignOut(host: host)) {
          guard let executable else { return }
          Task { await account.signOut(executable: executable) }
        }
      }
    } label: {
      label()
    }
    .menuStyle(.borderlessButton)
    .menuIndicator(.hidden)
    .fixedSize()
    .disabled(account.isBusy || executable == nil)
    .accessibilityLabel(Vocabulary.desktopServersMenu)
  }

  static func title(for server: ServerEntry, among servers: [ServerEntry]) -> String {
    let ambiguous = servers.contains { $0.profile != server.profile && $0.host == server.host && $0.email == server.email }
    let host: String
    if let email = server.email {
      host = ambiguous
        ? Vocabulary.desktopServersEntryProfile(host: server.host, email: email, profile: server.profile)
        : Vocabulary.desktopServersEntry(host: server.host, email: email)
    } else {
      host = server.host
    }
    guard let badge = server.badge, badge > 0 else { return host }
    return Vocabulary.desktopServersNeedsYou(host: host, count: badge)
  }
}

struct AddServerSheet: View {
  @ObservedObject var account: AccountModel
  let executable: URL?
  @Binding var isPresented: Bool
  @State private var address = ""
  @State private var task: Task<Void, Never>?

  private var isWaiting: Bool { task != nil }

  var body: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
      Text(Vocabulary.desktopServersAddTitle)
        .font(AgnesTheme.font(size: 18, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.desktopServersAddLede)
        .font(AgnesTheme.font(size: 13, weight: .regular))
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
      VStack(alignment: .leading, spacing: 6) {
        Text(Vocabulary.desktopInstanceAddressLabel)
          .font(AgnesTheme.font(size: 12, weight: .medium))
          .foregroundStyle(AgnesTheme.textSecondary)
        TextField(Vocabulary.desktopInstanceAddressPlaceholder, text: $address)
          .textFieldStyle(.roundedBorder)
          .autocorrectionDisabled()
          .disabled(isWaiting)
          .onSubmit(start)
      }
      if isWaiting {
        HStack(spacing: AgnesTheme.compactSpacing) {
          ProgressView().controlSize(.small)
          Text(Vocabulary.desktopConnectWaiting)
            .font(AgnesTheme.font(size: 12, weight: .regular))
            .foregroundStyle(AgnesTheme.textSecondary)
        }
      }
      if let failure = account.signInFailure, !isWaiting {
        Text(failure)
          .font(AgnesTheme.font(size: 12, weight: .regular))
          .foregroundStyle(AgnesTheme.warnInk)
          .fixedSize(horizontal: false, vertical: true)
      }
      HStack(spacing: AgnesTheme.compactSpacing) {
        Spacer()
        Button(Vocabulary.commonCancel, action: cancel)
          .buttonStyle(AgnesSecondaryButtonStyle())
        Button(Vocabulary.accountSignIn, action: start)
          .buttonStyle(AgnesPrimaryButtonStyle())
          .disabled(isWaiting || executable == nil || account.isBusy || trimmedAddress.isEmpty)
      }
    }
    .padding(AgnesTheme.sectionSpacing)
    .frame(width: 440)
    .onDisappear { task?.cancel() }
  }

  private var trimmedAddress: String {
    address.trimmingCharacters(in: .whitespacesAndNewlines)
  }

  private func start() {
    guard let executable, task == nil, !trimmedAddress.isEmpty else { return }
    let typed = trimmedAddress
    task = Task {
      let ran = await account.addServer(typedAddress: typed, executable: executable)
      let cancelled = Task.isCancelled
      task = nil
      if ran, !cancelled, account.signInFailure == nil { isPresented = false }
    }
  }

  private func cancel() {
    task?.cancel()
    isPresented = false
  }
}

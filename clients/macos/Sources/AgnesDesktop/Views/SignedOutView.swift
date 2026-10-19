import AgnesCore
import SwiftUI

/// The one state every screen shows when the CLI credential is missing or
/// expired (spec 3.8) — never a blank list.
struct SignedOutView: View {
  @ObservedObject var account: AccountModel
  let executable: URL?
  @State private var address = ""

  var body: some View {
    VStack(spacing: AgnesTheme.spacing) {
      AgnesTheme.mark
        .resizable()
        .scaledToFit()
        .frame(width: 44, height: 44)
      Text(Vocabulary.accountSignedInTitle)
        .font(AgnesTheme.font(size: 22, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.accountSignedOutLede)
        .font(AgnesTheme.font(size: 13, weight: .regular))
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
      if account.needsInstanceAddress {
        VStack(alignment: .leading, spacing: 6) {
          Text(Vocabulary.desktopInstanceAddressLabel)
            .font(AgnesTheme.font(size: 12, weight: .medium))
            .foregroundStyle(AgnesTheme.textSecondary)
          TextField(Vocabulary.desktopInstanceAddressPlaceholder, text: $address)
            .textFieldStyle(.roundedBorder)
            .autocorrectionDisabled()
            .onSubmit(signIn)
          Text(Vocabulary.desktopInstanceAddressLede)
            .font(AgnesTheme.font(size: 12, weight: .regular))
            .foregroundStyle(AgnesTheme.textMuted)
        }
      }
      if let failure = account.signInFailure {
        Text(failure)
          .font(AgnesTheme.font(size: 12, weight: .regular))
          .foregroundStyle(AgnesTheme.textSecondary)
          .multilineTextAlignment(.center)
      }
      Button(Vocabulary.accountSignIn, action: signIn)
        .buttonStyle(AgnesPrimaryButtonStyle())
        .disabled(executable == nil || account.isBusy || awaitingAddress)
    }
    .frame(maxWidth: 420)
    .padding(AgnesTheme.sectionSpacing)
  }

  private var awaitingAddress: Bool {
    account.needsInstanceAddress && address.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
  }

  private func signIn() {
    guard let executable, !awaitingAddress else { return }
    if account.needsInstanceAddress {
      Task { await account.signIn(executable: executable, typedAddress: address) }
    } else {
      Task { await account.signIn(executable: executable) }
    }
  }
}

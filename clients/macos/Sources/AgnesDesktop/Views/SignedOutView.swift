import SwiftUI

/// The one state every screen shows when the CLI credential is missing or
/// expired (spec 3.8) — never a blank list.
struct SignedOutView: View {
  @ObservedObject var account: AccountModel
  let executable: URL?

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
      if let failure = account.signInFailure {
        Text(failure)
          .font(AgnesTheme.font(size: 12, weight: .regular))
          .foregroundStyle(AgnesTheme.textSecondary)
          .multilineTextAlignment(.center)
      }
      Button(Vocabulary.accountSignIn) {
        guard let executable else { return }
        Task { await account.signIn(executable: executable) }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      .disabled(executable == nil || account.isBusy)
    }
    .frame(maxWidth: 420)
    .padding(AgnesTheme.sectionSpacing)
  }
}

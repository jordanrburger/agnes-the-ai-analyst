import AgnesCore
import SwiftUI

struct AccountRejectedView: View {
  @ObservedObject var account: AccountModel
  let reason: String
  let executable: URL?

  var body: some View {
    VStack(spacing: AgnesTheme.spacing) {
      Image(systemName: "hand.raised.fill")
        .font(AgnesTheme.font(size: 32, weight: .regular))
        .foregroundStyle(AgnesTheme.warnIcon)
      Text(Vocabulary.desktopAccountRejectedTitle)
        .font(AgnesTheme.font(size: 22, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(reason)
        .font(AgnesTheme.font(size: 13, weight: .medium))
        .foregroundStyle(AgnesTheme.text)
        .multilineTextAlignment(.center)
        .textSelection(.enabled)
      Text(Vocabulary.desktopAccountRejectedLede)
        .font(AgnesTheme.font(size: 13, weight: .regular))
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
      if let failure = account.signInFailure {
        Text(failure)
          .font(AgnesTheme.font(size: 12, weight: .regular))
          .foregroundStyle(AgnesTheme.textSecondary)
          .multilineTextAlignment(.center)
      }
      HStack(spacing: AgnesTheme.compactSpacing) {
        Button(Vocabulary.accountSignIn) {
          guard let executable else { return }
          Task { await account.signIn(executable: executable) }
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
        .disabled(executable == nil || account.isBusy)
        Button(Vocabulary.desktopRetry) {
          Task { await account.retry(executable: executable) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(account.isBusy)
      }
    }
    .frame(maxWidth: 460)
    .padding(AgnesTheme.sectionSpacing)
  }
}

struct AccountStatusBanner: View {
  @ObservedObject var account: AccountModel
  let executable: URL?

  var body: some View {
    if let title = account.state.title {
      HStack(alignment: .top, spacing: 10) {
        Image(systemName: "exclamationmark.triangle.fill")
          .foregroundStyle(AgnesTheme.warnIcon)
        VStack(alignment: .leading, spacing: 2) {
          Text(title)
            .font(AgnesTheme.font(size: 12, weight: .semibold))
            .foregroundStyle(AgnesTheme.text)
          Text(lede)
            .font(.caption)
            .foregroundStyle(AgnesTheme.textSecondary)
            .fixedSize(horizontal: false, vertical: true)
        }
        Spacer(minLength: 8)
        Button(Vocabulary.desktopRetry) {
          Task { await account.retry(executable: executable) }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(account.isBusy)
      }
      .padding(12)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(AgnesTheme.surfaceMuted)
    }
  }

  private var lede: String {
    if case .unavailable(let unavailability) = account.state {
      return unavailability.detail + " " + Vocabulary.desktopAccountUnavailableLede
    }
    return account.state.detail ?? ""
  }
}

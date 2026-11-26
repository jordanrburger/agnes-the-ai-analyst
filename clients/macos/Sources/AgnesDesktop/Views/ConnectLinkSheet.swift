import AgnesCore
import SwiftUI

struct ConnectLinkSheet: View {
  @ObservedObject var connect: ConnectLinkModel
  let proposal: ConnectProposal
  let executable: URL?

  var body: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
      if let title {
        Text(title)
          .font(AgnesTheme.font(size: 18, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
      }
      if connect.proposalChanged {
        Text(Vocabulary.desktopConnectChanged)
          .font(AgnesTheme.font(size: 12, weight: .medium))
          .foregroundStyle(AgnesTheme.warnInk)
      }
      Text(message)
        .font(AgnesTheme.font(size: 13, weight: .regular))
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
        .textSelection(.enabled)
      if connect.isWaiting {
        HStack(spacing: AgnesTheme.compactSpacing) {
          ProgressView().controlSize(.small)
          Text(Vocabulary.desktopConnectWaiting)
            .font(AgnesTheme.font(size: 12, weight: .regular))
            .foregroundStyle(AgnesTheme.textSecondary)
        }
      }
      if let failure = connect.failure {
        Text(failure)
          .font(AgnesTheme.font(size: 12, weight: .regular))
          .foregroundStyle(AgnesTheme.warnInk)
          .fixedSize(horizontal: false, vertical: true)
      }
      HStack(spacing: AgnesTheme.compactSpacing) {
        Spacer()
        if let confirmTitle, connect.failure == nil {
          Button(Vocabulary.commonCancel) { connect.cancel() }
            .buttonStyle(AgnesSecondaryButtonStyle())
          Button(confirmTitle) { connect.confirm(executable: executable) }
            .buttonStyle(AgnesPrimaryButtonStyle())
            .disabled(connect.isWaiting || executable == nil)
        } else {
          Button(Vocabulary.desktopSheetClose) { connect.cancel() }
            .buttonStyle(AgnesPrimaryButtonStyle())
        }
      }
    }
    .padding(AgnesTheme.sectionSpacing)
    .frame(width: 440)
  }

  private var title: String? {
    switch proposal {
    case .connect(let origin): Vocabulary.desktopConnectNewTitle(instance: origin.canonical)
    case .signIn(let origin), .signInServer(let origin, _):
      Vocabulary.desktopConnectSignedOutTitle(instance: origin.canonical)
    case .switchServer(let details):
      Vocabulary.desktopConnectSwitchTitle(instance: details.origin.canonical)
    case .addServer(let origin, _): Vocabulary.desktopConnectAddTitle(instance: origin.canonical)
    case .switchToServer(let origin, _): Vocabulary.desktopConnectSwitchTitle(instance: origin.canonical)
    case .invalidLink, .cliUnavailable, .cliTooOld: nil
    }
  }

  private var message: String {
    switch proposal {
    case .connect(let origin): Vocabulary.desktopConnectNewBody(instance: origin.canonical)
    case .signIn(let origin), .signInServer(let origin, _):
      Vocabulary.desktopConnectSignedOutBody(instance: origin.canonical)
    case .addServer(let origin, _): Vocabulary.desktopConnectAddBody(instance: origin.canonical)
    case .switchToServer(let origin, _): Vocabulary.desktopConnectSwitchProfileBody(instance: origin.canonical)
    case .switchServer(let details):
      Vocabulary.desktopConnectSwitchBody(
        profile: details.profile, account: details.account, current: details.currentServer,
        instance: details.origin.canonical)
    case .invalidLink: Vocabulary.desktopConnectInvalid
    case .cliUnavailable: Vocabulary.cliNotFound
    case .cliTooOld: Vocabulary.desktopConnectCliTooOld
    }
  }

  private var confirmTitle: String? {
    switch proposal {
    case .connect, .signIn, .signInServer: Vocabulary.accountSignIn
    case .addServer(let origin, _): Vocabulary.desktopConnectAddButton(instance: origin.canonical)
    case .switchToServer(let origin, _): Vocabulary.desktopConnectSwitchProfileButton(instance: origin.canonical)
    case .switchServer(let details):
      Vocabulary.desktopConnectSwitchButton(instance: details.origin.canonical)
    case .invalidLink, .cliUnavailable, .cliTooOld: nil
    }
  }
}

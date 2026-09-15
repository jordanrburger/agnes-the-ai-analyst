import AppKit
import SwiftUI

/// Cmd+, and the user menu's "Desktop settings…" item (spec 3.6): the CLI
/// path card, the signed-in account block with Sign out (spec 3.8), and the
/// Developer section — the one switch that reveals the Developer menu, the
/// chat inspector and the One-shot run window. Reachable before the CLI is
/// configured or signed in, which is why this is a `Settings` scene rather
/// than a rail destination.
struct DesktopSettingsView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  @State private var isSignOutConfirmationPresented = false

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: 22) {
        VStack(alignment: .leading, spacing: 6) {
          Text(Vocabulary.desktopSettingsHeading)
            .font(AgnesTheme.font(size: 27, weight: .bold, relativeTo: .largeTitle))
            .foregroundStyle(AgnesTheme.text)
          Text(Vocabulary.desktopSettingsLede)
            .font(AgnesTheme.font(size: 14, weight: .regular, relativeTo: .body))
            .foregroundStyle(AgnesTheme.textSecondary)
        }

        cliCard
        authenticationCard
        accountCard
        developerSection
      }
      .frame(maxWidth: 900, alignment: .leading)
      .padding(28)
      .frame(maxWidth: .infinity, alignment: .topLeading)
    }
    .background(AgnesTheme.canvas)
    // Round 1, Important 2 (ruling): a path change while Chat is connected
    // must not leave the live child silently running the old executable —
    // disconnect it and let the Chat screen's own reconnect banner explain
    // why.
    .onChange(of: app.preferredExecutablePath) { _, _ in
      Task { await chat.handleExecutablePathChanged() }
    }
  }

  private var cliCard: some View {
    VStack(alignment: .leading, spacing: 16) {
      HStack(alignment: .top) {
        VStack(alignment: .leading, spacing: 4) {
          Label(Vocabulary.desktopCliLabel, systemImage: "terminal")
            .font(.headline)
            .foregroundStyle(AgnesTheme.text)
          Text(Vocabulary.desktopCliPathHint)
            .font(.caption)
            .foregroundStyle(AgnesTheme.textMuted)
        }
        Spacer()
        CLIStatusBadge(status: app.cliStatus)
      }

      HStack(spacing: 9) {
        TextField(Vocabulary.desktopCliPathPlaceholder, text: $app.preferredExecutablePath)
          .textFieldStyle(.plain)
          .font(AgnesTheme.monoFont(size: 13, relativeTo: .body))
          .padding(.horizontal, 12)
          .frame(height: 40)
          .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: 9))
          .overlay {
            RoundedRectangle(cornerRadius: 9)
              .stroke(AgnesTheme.border, lineWidth: 1)
          }
          .disabled(app.hasActiveCLICommand)

        Button(Vocabulary.desktopCliChoose) {
          chooseExecutable()
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(app.hasActiveCLICommand)

        Button(Vocabulary.desktopCliCheckAgain) {
          Task { await app.verifyCLI() }
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
        .disabled(app.isVerifyingCLI)
      }

      if let path = app.resolvedExecutablePath {
        Label(path, systemImage: "checkmark.circle.fill")
          .font(.caption.monospaced())
          .foregroundStyle(.green)
          .textSelection(.enabled)
      }

      if case .unavailable(let message) = app.cliStatus {
        HStack(alignment: .top, spacing: 9) {
          Image(systemName: "exclamationmark.triangle.fill")
            .foregroundStyle(.orange)
          Text(message)
            .font(.caption)
            .foregroundStyle(AgnesTheme.textSecondary)
            .textSelection(.enabled)
        }
      }
    }
    .agnesCard(padding: 20)
  }

  private var authenticationCard: some View {
    VStack(alignment: .leading, spacing: 13) {
      Label(Vocabulary.desktopAuthenticationHeading, systemImage: "lock.shield")
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)

      Text(Vocabulary.desktopAuthenticationBody)
      .font(AgnesTheme.font(size: 14, weight: .regular, relativeTo: .body))
      .foregroundStyle(AgnesTheme.textSecondary)
      .fixedSize(horizontal: false, vertical: true)
    }
    .agnesCard(padding: 20)
  }

  /// Spec 3.6/3.8: name, email, instance web URL and Sign out — reachable
  /// from Desktop settings as well as the user menu. Fix round 1, Minor 2:
  /// this screen is explicitly reachable "before the CLI is configured or
  /// signed in" (spec 3.6), so the signed-out case gets its own affordance
  /// rather than silently rendering nothing.
  @ViewBuilder
  private var accountCard: some View {
    VStack(alignment: .leading, spacing: 13) {
      Label(Vocabulary.desktopAccountHeading, systemImage: "person.crop.circle")
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)

      if let identity = account.identity {
        VStack(alignment: .leading, spacing: 4) {
          Text(identity.name)
            .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .body))
            .foregroundStyle(AgnesTheme.text)
          Text(identity.email)
            .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
            .foregroundStyle(AgnesTheme.textSecondary)
            .textSelection(.enabled)
          Text(identity.instance.webUrl)
            .font(AgnesTheme.monoFont(size: 12, relativeTo: .footnote))
            .foregroundStyle(AgnesTheme.textMuted)
            .textSelection(.enabled)
        }

        Button(Vocabulary.accountSignOut, role: .destructive) {
          isSignOutConfirmationPresented = true
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .disabled(account.isBusy)
      } else {
        Text(Vocabulary.accountSignedOutLede)
          .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
          .foregroundStyle(AgnesTheme.textSecondary)

        Button(Vocabulary.accountSignIn) {
          guard let executable = app.executableURL else { return }
          Task { await account.signIn(executable: executable) }
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
        .disabled(app.executableURL == nil || account.isBusy)
      }
    }
    .agnesCard(padding: 20)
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

  /// Spec 3.6: the one switch that reveals every developer-only surface.
  /// The command-surface card lives here, inside Developer, rather than as
  /// its own top-level card — it is a developer surface, not something the
  /// default app shows.
  private var developerSection: some View {
    VStack(alignment: .leading, spacing: 16) {
      Label(Vocabulary.desktopDeveloper, systemImage: "hammer")
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)

      Toggle(
        Vocabulary.desktopDeveloperShowTools,
        isOn: Binding(
          get: { app.isDeveloperModeEnabled },
          set: { app.setDeveloperMode($0) }
        )
      )
      .toggleStyle(.switch)

      if app.isDeveloperModeEnabled {
        commandCard
      }
    }
    .agnesCard(padding: 20)
  }

  private var commandCard: some View {
    VStack(alignment: .leading, spacing: 12) {
      Label(Vocabulary.desktopDeveloperCommandSurface, systemImage: "chevron.left.forwardslash.chevron.right")
        .font(.headline)
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.desktopCommandSurfaceLede)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)

      VStack(alignment: .leading, spacing: 8) {
        command("agnes library list --json")
        command("agnes library show <kind> <id> --json")
        command("agnes library add <kind> <id> --json")
        command("agnes library remove <kind> <id> --json")
        command("agnes library upload <path> --json")
        command("agnes agent list --json")
        command("agnes agent usage <slug> --json")
        command("agnes chat --agent <slug> --once <prompt> --json")
        command("agnes chat sessions --json")
        command("agnes chat --agent <slug> --jsonl")
        command("agnes chat --session <session-id> --jsonl")
      }

      Text(Vocabulary.desktopCommandSurfaceNote)
      .font(.caption)
      .foregroundStyle(AgnesTheme.textMuted)
      .fixedSize(horizontal: false, vertical: true)
    }
    .padding(.top, 4)
  }

  private func command(_ value: String) -> some View {
    Text(value)
      .font(AgnesTheme.monoFont(size: 12, relativeTo: .footnote))
      .foregroundStyle(AgnesTheme.textSecondary)
      .textSelection(.enabled)
      .padding(.horizontal, 11)
      .padding(.vertical, 8)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: 7))
  }

  private func chooseExecutable() {
    let panel = NSOpenPanel()
    panel.title = Vocabulary.desktopChooseCliPanelTitle
    panel.prompt = Vocabulary.desktopChooseCliPanelPrompt
    panel.canChooseDirectories = false
    panel.canChooseFiles = true
    panel.allowsMultipleSelection = false

    if panel.runModal() == .OK, let url = panel.url {
      app.preferredExecutablePath = url.path
    }
  }
}

private struct CLIStatusBadge: View {
  let status: AppModel.CLIStatus

  var body: some View {
    HStack(spacing: 6) {
      if case .checking = status {
        ProgressView()
          .controlSize(.mini)
      } else {
        Circle()
          .fill(color)
          .frame(width: 7, height: 7)
      }
      Text(label)
        .font(.caption.weight(.semibold))
        .lineLimit(1)
    }
    .foregroundStyle(AgnesTheme.textSecondary)
    .padding(.horizontal, 9)
    .padding(.vertical, 5)
    .background(AgnesTheme.surfaceMuted, in: Capsule())
    .overlay {
      Capsule().stroke(AgnesTheme.border, lineWidth: 1)
    }
  }

  private var color: Color {
    switch status {
    case .ready: .green
    case .unavailable: .orange
    case .checking: AgnesTheme.action
    case .idle: AgnesTheme.textMuted
    }
  }

  private var label: String {
    switch status {
    case .idle: "Not checked"
    case .checking: "Checking…"
    case .ready(let version): "Ready · \(version)"
    case .unavailable: "Needs attention"
    }
  }
}

import AgnesCore
import SwiftUI

struct ChatEmptyStateView: View {
  @ObservedObject var dashboard: ChatDashboardModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  private var brand: String { account.identity?.brand.name ?? Vocabulary.brandDefaultName }
  private var firstName: String { account.identity?.firstName ?? "" }

  var body: some View {
    ScrollView {
      VStack(spacing: AgnesTheme.sectionSpacing) {
        header
        ChatComposerView(model: chat, app: app, account: account, isHero: true)
        suggestionsBand
        trustLine
      }
      .padding(.horizontal, AgnesTheme.sectionSpacing)
      .padding(.vertical, 48)
      .frame(maxWidth: 720)
      .frame(maxWidth: .infinity)
    }
    .frame(maxWidth: .infinity, maxHeight: .infinity)
    .task(id: app.executableURL) {
      guard let executable = app.executableURL else { return }
      await dashboard.ensureLoaded(executable: executable)
    }
  }

  private var header: some View {
    VStack(spacing: 10) {
      // `dashboard.now` (refreshed on every `refresh(executable:)`,
      // including the spec 3.9 visibility timer), not a `Date()` read at
      // body-evaluation time — a window left open across noon or 18:00
      // now re-evaluates the greeting on the same cadence everything else
      // does.
      HStack(spacing: 6) {
        Image(systemName: ChatDashboardModel.isEvening(dashboard.now) ? "moon.fill" : "sun.max.fill")
          .foregroundStyle(AgnesTheme.warnIcon)
          .accessibilityHidden(true)
        Text(ChatDashboardModel.greeting(for: dashboard.now, firstName: firstName))
          .font(AgnesTheme.font(size: 14, weight: .medium))
          .foregroundStyle(AgnesTheme.textSecondary)
      }
      orb
      Text(Vocabulary.chatAskAnythingLede(brand: brand))
        .font(AgnesTheme.font(size: 14))
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
    }
    .frame(maxWidth: .infinity)
  }

  private var orb: some View {
    ZStack {
      Circle()
        .fill(
          RadialGradient(
            colors: [AgnesTheme.assistant.opacity(0.28), AgnesTheme.assistant.opacity(0)],
            center: .center, startRadius: 0, endRadius: AgnesTheme.orbSize))
        .frame(width: AgnesTheme.orbSize * 2, height: AgnesTheme.orbSize * 2)
      AgnesTheme.mark.resizable().scaledToFit()
        .frame(width: AgnesTheme.orbSize, height: AgnesTheme.orbSize)
    }
    .frame(height: AgnesTheme.orbSize + 24)
    .accessibilityHidden(true)
  }

  @ViewBuilder
  private var suggestionsBand: some View {
    VStack(alignment: .leading, spacing: 10) {
      Text(Vocabulary.chatSuggestedForYou)
        .agnesSectionLabel()

      // Spec 3.2: only a `prompt` suggestion this build can send is offered.
      let promptable = dashboard.promptableSuggestions
      if !promptable.isEmpty {
        VStack(spacing: 8) {
          ForEach(promptable) { suggestion in
            suggestionChip(suggestion)
          }
        }
      }

      if let status = dashboard.statusText {
        HStack(spacing: 10) {
          Text(status)
            .font(.caption)
            .foregroundStyle(AgnesTheme.textMuted)
          // Spec 3.2: a failed fetch always offers a retry, never the empty
          // state alone.
          if dashboard.loadState == .failed {
            Button(Vocabulary.retryButton) {
              Task {
                guard let executable = app.executableURL else { return }
                await dashboard.refresh(executable: executable)
              }
            }
            .buttonStyle(AgnesSecondaryButtonStyle())
          }
        }
        // The empty (never the failed) result also carries a second
        // line naming what to do instead.
        if let lede = dashboard.statusLede(brand: brand) {
          Text(lede)
            .font(.caption)
            .foregroundStyle(AgnesTheme.textMuted)
        }
      }
    }
    .frame(maxWidth: .infinity, alignment: .leading)
  }

  /// A chip clicked here has no conversation and no
  /// CLI child to send into — it opens a new one with the account's
  /// default agent and sends the prompt once connected
  /// (`ChatModel.sendSuggestionFromEmptyState`), and is disabled with the
  /// gate reason while that is not yet possible (a transition already in
  /// flight, or no default agent known yet).
  private func suggestionChip(_ suggestion: ChatSuggestion) -> some View {
    let blockedReason = chat.suggestionChipBlockedReason
    return Button {
      guard let text = suggestion.promptText else { return }
      Task { await chat.sendSuggestionFromEmptyState(text) }
    } label: {
      HStack(spacing: 10) {
        Image(systemName: "bubble.left")
          .foregroundStyle(AgnesTheme.textMuted)
          .accessibilityHidden(true)
        (Text(suggestion.label).foregroundColor(AgnesTheme.text)
          + Text(suggestion.provenance.map { " " + $0 } ?? "").foregroundColor(AgnesTheme.textMuted))
          .font(AgnesTheme.bodyFont)
          .lineLimit(2)
        Spacer(minLength: 0)
      }
      .padding(.horizontal, 12)
      .frame(minHeight: 38)
      .frame(maxWidth: .infinity, alignment: .leading)
      .contentShape(Rectangle())
      .agnesRowHighlight(isSelected: false)
    }
    .buttonStyle(.plain)
    .disabled(blockedReason != nil)
    .help(blockedReason ?? "")
    // The server's `description` field, surfaced as assistive detail
    // — verbatim `chat_dashboard.js`'s own chip aria-label
    // (`ChatSuggestion.accessibilityValue`).
    .accessibilityValue(suggestion.accessibilityValue)
  }

  /// Spec 3.9: "Always in sync" is entitled only by a refresh that actually
  /// succeeded; a failed one shows the offline notice instead.
  @ViewBuilder
  private var trustLine: some View {
    if chat.lastRefreshSucceeded {
      HStack(spacing: 8) {
        Text(Vocabulary.chatTrustLine)
        Button(Vocabulary.chatSeeHowAgnesWorks(brand: brand)) {
          WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.howItWorks)
        }
        .buttonStyle(.plain)
        .foregroundStyle(AgnesTheme.action)
      }
      .font(.caption)
      .foregroundStyle(AgnesTheme.textMuted)
    } else {
      Text(Vocabulary.chatOfflineNotice)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }
}

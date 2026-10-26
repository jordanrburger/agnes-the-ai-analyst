import AgnesCore
import SwiftUI

/// The Agents screen (spec 3.4): header, Ready and Drafts bands of cards led
/// by a dashed "+ New agent" card, an empty state, and browser-located
/// management. The desktop never mutates an agent — every card either opens
/// a chat (`ChatModel.openNew(agentSlug:)`) or jumps to the web builder
/// (`WebLinkOpener`).
struct AgentsView: View {
  @ObservedObject var model: AgentsBrowseModel
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  @ObservedObject var agentConversations: AgentConversationsModel

  @State private var detailCard: AgentCard?

  private var executable: URL? { app.executableURL }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        header
        content
      }
      .frame(maxWidth: 1220, alignment: .leading)
      .padding(28)
      .frame(maxWidth: .infinity)
    }
    .background(AgnesTheme.canvas)
    // Foreground/timer/browser-jump refreshes are `RefreshCoordinator`'s job
    // now (spec 3.9, Task 8); this view keeps only the load that covers
    // Agents being the very first destination shown, before that shared
    // refresh has necessarily run against a resolved executable.
    .task(id: executable) {
      guard let executable else { return }
      await model.ensureLoaded(executable: executable)
    }
    .sheet(item: $detailCard) { card in
      AgentDetailSheet(
        card: card, app: app, chat: chat, account: account,
        mainSessionID: mainSessionID(for: card))
    }
  }

  private func mainSessionID(for card: AgentCard) -> String? {
    agentConversations.rows.first { $0.agentID == card.id }?.sessionID
  }

  // "+ New agent" is no longer a header button — web evidence §4
  // (`agents.html::newCard`/`group`) is explicit that it is the first CARD
  // of whichever band renders first, not a toolbar action.
  private var header: some View {
    VStack(alignment: .leading, spacing: 6) {
      Text(Vocabulary.agentsTitle)
        .font(AgnesTheme.pageTitleFont)
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.desktopAgentsLede)
        .font(AgnesTheme.font(size: 14, weight: .regular))
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
    }
  }

  @ViewBuilder
  private var content: some View {
    if model.needsCLIUpdate {
      updateCLINotice
    } else if model.isLoading, model.isEmpty {
      VStack(spacing: 14) {
        ProgressView().controlSize(.large)
      }
      .frame(maxWidth: .infinity, minHeight: 220)
    } else if let error = model.errorMessage, model.isEmpty {
      // Distinct from "no agents yet" (spec 3.4): a load failure must never
      // read as an empty library of agents. This full-pane state only
      // applies while nothing has loaded yet — the `model.isEmpty` guard
      // mirrors `LibraryView`'s `model.model == nil`.
      errorState(error)
    } else if model.isEmpty {
      emptyState
    } else {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        // A refresh failure while a list is already loaded (the common
        // case: the `didBecomeActive` refresh after a browser jump) must
        // never wipe that list — it shows as a banner over the stale
        // content instead.
        if let error = model.errorMessage {
          staleDataBanner(error)
        }
        band(
          title: Vocabulary.agentsReady, lede: Vocabulary.agentsReadyLede, cards: model.ready,
          leadsWithNewAgent: !model.ready.isEmpty)
        band(
          title: Vocabulary.agentsDrafts, lede: Vocabulary.agentsDraftsLede, cards: model.drafts,
          leadsWithNewAgent: model.ready.isEmpty && !model.drafts.isEmpty)
      }
    }
  }

  private var updateCLINotice: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(Vocabulary.desktopUpdateCLI)
        .font(AgnesTheme.font(size: 14, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
    }
    .agnesCard(padding: 20)
  }

  // Leads with a `Vocabulary` headline; the raw CLI/decoder message is
  // secondary detail text, never the headline.
  private func errorState(_ message: String) -> some View {
    VStack(spacing: 8) {
      Text(Vocabulary.agentsLoadFailed)
        .font(AgnesTheme.font(size: 14, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(message)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
      Button(Vocabulary.retryButton) {
        guard let executable else { return }
        Task { await model.refresh(executable: executable) }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      .padding(.top, 4)
    }
    .frame(maxWidth: .infinity, minHeight: 220)
  }

  private func staleDataBanner(_ message: String) -> some View {
    HStack(alignment: .top, spacing: 10) {
      Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(AgnesTheme.warnInk)
      VStack(alignment: .leading, spacing: 2) {
        Text(Vocabulary.agentsLoadFailed)
          .font(.caption.weight(.semibold))
          .foregroundStyle(AgnesTheme.text)
        Text(message)
          .font(.caption)
          .foregroundStyle(AgnesTheme.textSecondary)
      }
      Spacer(minLength: 8)
    }
    .padding(12)
    .frame(maxWidth: .infinity, alignment: .leading)
    .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
  }

  private var emptyState: some View {
    VStack(spacing: 8) {
      Text(Vocabulary.agentsEmptyTitle)
        .font(AgnesTheme.font(size: 16, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.agentsEmptyLede)
        .font(AgnesTheme.font(size: 13, weight: .regular))
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: 420)
      // Every browser-located control — this one included — carries the
      // external-link glyph and "Opens in your browser" help, per spec
      // principle 6.
      Button {
        openBuilder(path: Vocabulary.Path.agentsNew)
      } label: {
        HStack(spacing: 4) {
          Text(Vocabulary.agentsBuildOne)
          Image(systemName: "arrow.up.forward.square")
        }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      .help(Vocabulary.opensInYourBrowser)
      .padding(.top, 4)
    }
    .frame(maxWidth: .infinity, minHeight: 220)
  }

  @ViewBuilder
  private func band(title: String, lede: String, cards: [AgentCard], leadsWithNewAgent: Bool)
    -> some View
  {
    if !cards.isEmpty || leadsWithNewAgent {
      VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
        VStack(alignment: .leading, spacing: 2) {
          Text(title)
            .font(AgnesTheme.font(size: 18, weight: .semibold))
            .foregroundStyle(AgnesTheme.text)
          Text(lede)
            .font(AgnesTheme.font(size: 13, weight: .regular))
            .foregroundStyle(AgnesTheme.textSecondary)
        }
        LazyVGrid(
          columns: [GridItem(.adaptive(minimum: 280, maximum: 380), spacing: 12)], spacing: 12
        ) {
          if leadsWithNewAgent {
            NewAgentCardView {
              openBuilder(path: Vocabulary.Path.agentsNew)
            }
          }
          ForEach(cards) { card in
            AgentCardView(
              card: card, chat: chat, app: app, account: account,
              mainSessionID: mainSessionID(for: card)
            ) {
              detailCard = card
            }
          }
        }
      }
    }
  }

  private func openBuilder(path: String) {
    WebLinkOpener.open(webUrl: account.webUrl, path: path)
  }
}

/// The dashed "+ New agent" card (web evidence §4: `agents.html::newCard`) —
/// a peer of the cards beside it in size, deliberately not one in fill. It
/// now leads whichever band renders first (never a header button) and, being
/// a browser jump on the desktop, carries the external-link glyph and "Opens
/// in your browser" help.
private struct NewAgentCardView: View {
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      HStack(spacing: 6) {
        // The web's "+" glyph is `aria-hidden` decoration beside the "New
        // agent" text (agents.html::newCard) — an SF Symbol here plays the
        // same purely-decorative role rather than a second text literal.
        Image(systemName: "plus").font(AgnesTheme.font(size: 15, weight: .semibold))
        Text(Vocabulary.agentsNew).font(AgnesTheme.font(size: 14, weight: .semibold))
        Image(systemName: "arrow.up.forward.square").font(.caption)
      }
      .foregroundStyle(AgnesTheme.textSecondary)
      .frame(maxWidth: .infinity, minHeight: 158)
    }
    .buttonStyle(.plain)
    .background(
      RoundedRectangle(cornerRadius: AgnesTheme.controlRadius)
        .strokeBorder(AgnesTheme.border, style: StrokeStyle(lineWidth: 1.5, dash: [5, 4]))
    )
    .background(AgnesTheme.surfaceMuted, in: RoundedRectangle(cornerRadius: AgnesTheme.controlRadius))
    .help(Vocabulary.opensInYourBrowser)
  }
}

private struct AgentCardView: View {
  let card: AgentCard
  @ObservedObject var chat: ChatModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  let mainSessionID: String?
  let onDetails: () -> Void

  /// A server-sent empty string is "no role" too, same as `nil` — `canChat`
  /// already treats an empty slug as absent for the same reason.
  private var roleText: String {
    let trimmed = card.role?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    return trimmed.isEmpty ? Vocabulary.agentsNoRole : trimmed
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 10) {
      HStack(alignment: .top, spacing: 10) {
        initialsTile
        VStack(alignment: .leading, spacing: 3) {
          Text(card.name ?? Vocabulary.agentsUntitled)
            .font(AgnesTheme.font(size: 15, weight: .semibold))
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(2)
            .help(card.name ?? Vocabulary.agentsUntitled)
          statusMark
        }
        Spacer(minLength: 0)
        trailingControl
      }

      Text(roleText)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .lineLimit(2)

      Spacer(minLength: 0)

      HStack(alignment: .center, spacing: AgnesTheme.compactSpacing) {
        Text(
          Vocabulary.agentsCounts(
            knowledge: card.counts.knowledge, tools: card.counts.tools,
            surfaces: card.counts.surfaces)
        )
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .lineLimit(1)
        .truncationMode(.tail)
        Spacer(minLength: 0)
        if card.canChat, let slug = card.slug {
          Button {
            Task {
              await app.openAgentConversation(agentSlug: slug, sessionID: mainSessionID, chat: chat)
            }
          } label: {
            Label(Vocabulary.agentsChat, systemImage: "bubble.left")
              .lineLimit(1)
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .fixedSize()
        }
        actionsMenu
      }
    }
    .frame(maxWidth: .infinity, minHeight: 158, alignment: .topLeading)
    .agnesCard(padding: 16)
  }

  private var actionsMenu: some View {
    Menu {
      Button(Vocabulary.agentsDetails, action: onDetails)
      if case .manageInBrowser(let path) = AgentsBrowseModel.trailingControl(for: card) {
        Button {
          WebLinkOpener.open(webUrl: account.webUrl, path: path)
        } label: {
          Label(Vocabulary.agentsManage, systemImage: "arrow.up.forward.square")
        }
        .help(Vocabulary.opensInYourBrowser)
      }
      if let deletePath = AgentsBrowseModel.deleteControl(for: card) {
        Divider()
        Button(role: .destructive) {
          WebLinkOpener.open(webUrl: account.webUrl, path: deletePath)
        } label: {
          Label(Vocabulary.agentsDelete, systemImage: "arrow.up.forward.square")
        }
        .help(Vocabulary.opensInYourBrowser)
      }
    } label: {
      Image(systemName: "ellipsis")
        .frame(width: 28, height: 28)
        .contentShape(Rectangle())
    }
    .menuStyle(.borderlessButton)
    .menuIndicator(.hidden)
    .fixedSize()
    .accessibilityLabel(Vocabulary.desktopRowMoreActions)
  }

  @ViewBuilder
  private var initialsTile: some View {
    let tile = RoundedRectangle(cornerRadius: AgnesTheme.cardRadius)
    if card.ownership.kind == "default" {
      AgnesTheme.mark.resizable().scaledToFit()
        .padding(6)
        .frame(width: AgnesTheme.agentTileSize, height: AgnesTheme.agentTileSize)
        .background(AgnesTheme.surfaceMuted, in: tile)
        .accessibilityHidden(true)
    } else {
      Text(initials)
        .font(AgnesTheme.font(size: 14, weight: .semibold))
        .foregroundStyle(AgnesTheme.agentTileInk)
        .frame(width: AgnesTheme.agentTileSize, height: AgnesTheme.agentTileSize)
        .background(AgnesTheme.agentTileBackground, in: tile)
        .accessibilityHidden(true)
    }
  }

  private var initials: String {
    if let initials = card.initials { return initials }
    let words = (card.name ?? "").split(separator: " ").prefix(2)
    return words.compactMap { $0.first.map(String.init) }.joined().uppercased()
  }

  @ViewBuilder
  private var statusMark: some View {
    switch AgentStatusMark(statusRaw: card.statusRaw) {
    case .ready:
      statusWord(Vocabulary.agentsReady, color: AgnesTheme.successInk)
    case .needsYou:
      statusWord(
        Vocabulary.desktopAgentStatusNeedsYou, color: AgnesTheme.warnInk,
        systemImage: "exclamationmark.triangle.fill", iconColor: AgnesTheme.warnIcon)
    case .failed:
      statusWord(
        Vocabulary.desktopExpertOutcomeFailed, color: AgnesTheme.dangerInk,
        systemImage: "xmark.octagon.fill", iconColor: AgnesTheme.dangerInk)
    case .paused:
      statusWord(Vocabulary.desktopAgentStatusPaused, color: AgnesTheme.textMuted)
    case .notPublished:
      statusWord(Vocabulary.desktopAgentStatusNotPublished, color: AgnesTheme.textMuted)
    case .other(let label):
      statusWord(label, color: AgnesTheme.textMuted)
    }
  }

  private func statusWord(
    _ word: String, color: Color, systemImage: String? = nil, iconColor: Color? = nil
  ) -> some View {
    HStack(spacing: 4) {
      if let systemImage {
        Image(systemName: systemImage)
          .font(AgnesTheme.font(size: 11))
          .foregroundStyle(iconColor ?? color)
          .accessibilityHidden(true)
      }
      Text(word)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(color)
    }
  }

  @ViewBuilder
  private var trailingControl: some View {
    switch AgentsBrowseModel.trailingControl(for: card) {
    case .defaultLock(let label):
      Label(label, systemImage: "lock.fill")
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
        .lineLimit(1)
        .truncationMode(.tail)
        .help(label)
    case .sharedLabel(let label):
      Label(label, systemImage: "person.2.fill")
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
        .lineLimit(1)
        .truncationMode(.tail)
    case .manageInBrowser, .none:
      EmptyView()
    }
  }
}

import SwiftUI

/// The Agents screen (spec 3.4): header, "+ New agent", Ready and Drafts
/// bands of cards, an empty state, and browser-located management. The
/// desktop never mutates an agent — every card either opens a chat
/// (`ChatModel.openNew(agentSlug:)`) or jumps to the web builder
/// (`WebLinkOpener`).
struct AgentsView: View {
  @ObservedObject var model: AgentsBrowseModel
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel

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
    // Task 8 replaces this with the shared refresh-on-focus coordinator
    // (spec 3.4/3.9); this view keeps only its own `.task` until then.
    .task(id: executable) {
      model.onAuthenticationFailure = { error in account.handle(error) }
      guard let executable else { return }
      await model.refresh(executable: executable)
    }
    .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) {
      _ in
      guard let executable else { return }
      Task { await model.refresh(executable: executable) }
    }
  }

  private var header: some View {
    HStack(alignment: .firstTextBaseline) {
      VStack(alignment: .leading, spacing: 6) {
        Text(Vocabulary.agentsTitle)
          .font(.system(size: 27, weight: .bold))
          .foregroundStyle(AgnesTheme.text)
        Text(Vocabulary.agentsLede)
          .font(.system(size: 14))
          .foregroundStyle(AgnesTheme.textSecondary)
          .fixedSize(horizontal: false, vertical: true)
      }
      Spacer(minLength: AgnesTheme.spacing)
      newAgentButton
    }
  }

  private var newAgentButton: some View {
    Button {
      openBuilder(path: Vocabulary.Path.agentsNew)
    } label: {
      Text(Vocabulary.agentsNew)
    }
    .buttonStyle(AgnesPrimaryButtonStyle())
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
    } else if let error = model.errorMessage {
      // Distinct from "no agents yet" (spec 3.4): a load failure must never
      // read as an empty library of agents.
      errorState(error)
    } else if model.isEmpty {
      emptyState
    } else {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        band(
          title: Vocabulary.agentsReady, lede: Vocabulary.agentsReadyLede, cards: model.ready)
        band(
          title: Vocabulary.agentsDrafts, lede: Vocabulary.agentsDraftsLede, cards: model.drafts)
      }
    }
  }

  private var updateCLINotice: some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(Vocabulary.desktopUpdateCLI)
        .font(.system(size: 14, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
    }
    .agnesCard(padding: 20)
  }

  private func errorState(_ message: String) -> some View {
    VStack(spacing: 12) {
      Text(message)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
      Button(Vocabulary.retryButton) {
        guard let executable else { return }
        Task { await model.refresh(executable: executable) }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
    }
    .frame(maxWidth: .infinity, minHeight: 220)
  }

  private var emptyState: some View {
    VStack(spacing: 12) {
      Text(Vocabulary.agentsEmptyTitle)
        .font(.system(size: 16, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
      Button(Vocabulary.agentsBuildOne) {
        openBuilder(path: Vocabulary.Path.agentsNew)
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
    }
    .frame(maxWidth: .infinity, minHeight: 220)
  }

  @ViewBuilder
  private func band(title: String, lede: String, cards: [AgentCard]) -> some View {
    if !cards.isEmpty {
      VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
        VStack(alignment: .leading, spacing: 2) {
          Text(title)
            .font(.system(size: 18, weight: .semibold))
            .foregroundStyle(AgnesTheme.text)
          Text(lede)
            .font(.system(size: 13))
            .foregroundStyle(AgnesTheme.textSecondary)
        }
        LazyVGrid(
          columns: [GridItem(.adaptive(minimum: 280, maximum: 380), spacing: 12)], spacing: 12
        ) {
          ForEach(cards) { card in
            AgentCardView(card: card, model: model, chat: chat, app: app, account: account)
          }
        }
      }
    }
  }

  private func openBuilder(path: String) {
    WebLinkOpener.open(webUrl: account.webUrl, path: path)
  }
}

/// One card in a band: glyph, name, status pill, role line, counts footer,
/// Chat (only with a usable slug), and the trailing control from
/// `AgentsBrowseModel.trailingControl(for:)`.
private struct AgentCardView: View {
  let card: AgentCard
  @ObservedObject var model: AgentsBrowseModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      HStack(alignment: .top, spacing: AgnesTheme.compactSpacing) {
        Image(systemName: "person.crop.circle")
          .foregroundStyle(AgnesTheme.textMuted)
        VStack(alignment: .leading, spacing: 2) {
          Text(card.name ?? Vocabulary.agentsUntitled)
            .font(.system(size: 14, weight: .medium))
            .foregroundStyle(AgnesTheme.text)
          statusPill
        }
        Spacer(minLength: 0)
        trailingControl
      }

      Text(card.role ?? Vocabulary.agentsNoRole)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textSecondary)
        .lineLimit(2)

      Text(
        Vocabulary.agentsCounts(
          knowledge: card.counts.knowledge, tools: card.counts.tools,
          surfaces: card.counts.surfaces)
      )
      .font(.caption)
      .foregroundStyle(AgnesTheme.textMuted)

      HStack {
        Spacer(minLength: 0)
        if card.canChat {
          Button(Vocabulary.agentsChat) {
            app.selectedDestination = .chat
            Task { await chat.openNew(agentSlug: card.slug!) }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
        }
        if let deletePath = AgentsBrowseModel.deleteControl(for: card) {
          Button(role: .destructive) {
            WebLinkOpener.open(webUrl: account.webUrl, path: deletePath)
          } label: {
            HStack(spacing: 4) {
              Text(Vocabulary.agentsDelete)
              Image(systemName: "arrow.up.forward.square")
            }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .help(Vocabulary.opensInYourBrowser)
        }
      }
    }
    .padding(14)
    .agnesCard(padding: 0)
  }

  @ViewBuilder
  private var statusPill: some View {
    switch card.status {
    case .ready:
      Text(Vocabulary.agentsStatusReady).font(.caption).foregroundStyle(AgnesTheme.textSecondary)
    case .draft, nil:
      Text(card.status == nil ? card.statusLabel : Vocabulary.agentsStatusDraft)
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }

  @ViewBuilder
  private var trailingControl: some View {
    switch AgentsBrowseModel.trailingControl(for: card) {
    case .defaultLock(let label):
      Label(label, systemImage: "lock.fill")
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
    case .sharedLabel(let label):
      Label(label, systemImage: "person.2.fill")
        .font(.caption)
        .foregroundStyle(AgnesTheme.textMuted)
    case .manageInBrowser(let path):
      Button {
        WebLinkOpener.open(webUrl: account.webUrl, path: path)
      } label: {
        HStack(spacing: 4) {
          Text(Vocabulary.agentsManage)
          Image(systemName: "arrow.up.forward.square")
        }
      }
      .buttonStyle(.plain)
      .foregroundStyle(AgnesTheme.action)
      .help(Vocabulary.opensInYourBrowser)
    case .none:
      EmptyView()
    }
  }
}

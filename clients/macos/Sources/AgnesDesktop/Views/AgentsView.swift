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
      await model.refresh(executable: executable)
    }
  }

  // Fix round 1, Important 3: "+ New agent" is no longer a header button —
  // web evidence §4 (`agents.html::newCard`/`group`) is explicit that it is
  // the first CARD of whichever band renders first, not a toolbar action.
  private var header: some View {
    VStack(alignment: .leading, spacing: 6) {
      Text(Vocabulary.agentsTitle)
        .font(AgnesTheme.font(size: 27, weight: .bold, relativeTo: .largeTitle))
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.agentsLede)
        .font(AgnesTheme.font(size: 14, weight: .regular, relativeTo: .subheadline))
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
      // read as an empty library of agents. Fix round 1, Important 4: this
      // full-pane state only applies while nothing has loaded yet — the
      // `model.isEmpty` guard mirrors `LibraryView`'s `model.model == nil`.
      errorState(error)
    } else if model.isEmpty {
      emptyState
    } else {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        // Fix round 1, Important 4: a refresh failure while a list is
        // already loaded (the common case: the `didBecomeActive` refresh
        // after a browser jump) must never wipe that list — it shows as a
        // banner over the stale content instead.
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
        .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .subheadline))
        .foregroundStyle(AgnesTheme.text)
    }
    .agnesCard(padding: 20)
  }

  // Fix round 1, Important 5: leads with a `Vocabulary` headline; the raw
  // CLI/decoder message is secondary detail text, never the headline.
  private func errorState(_ message: String) -> some View {
    VStack(spacing: 8) {
      Text(Vocabulary.agentsLoadFailed)
        .font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .subheadline))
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
      Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(.orange)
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
        .font(AgnesTheme.font(size: 16, weight: .semibold, relativeTo: .headline))
        .foregroundStyle(AgnesTheme.text)
      Text(Vocabulary.agentsEmptyLede)
        .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
        .foregroundStyle(AgnesTheme.textSecondary)
        .multilineTextAlignment(.center)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: 420)
      // Fix round 1, Important 2: every browser-located control — this one
      // included — carries the external-link glyph and "Opens in your
      // browser" help, per spec principle 6.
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
            .font(AgnesTheme.font(size: 18, weight: .semibold, relativeTo: .title3))
            .foregroundStyle(AgnesTheme.text)
          Text(lede)
            .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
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
            AgentCardView(card: card, chat: chat, app: app, account: account)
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
/// a peer of the cards beside it in size, deliberately not one in fill.
/// Fix round 1, Important 2 + 3: it now leads whichever band renders first
/// (never a header button) and, being a browser jump on the desktop, carries
/// the external-link glyph and "Opens in your browser" help.
private struct NewAgentCardView: View {
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      HStack(spacing: 6) {
        // The web's "+" glyph is `aria-hidden` decoration beside the "New
        // agent" text (agents.html::newCard) — an SF Symbol here plays the
        // same purely-decorative role rather than a second text literal.
        Image(systemName: "plus").font(AgnesTheme.font(size: 15, weight: .semibold, relativeTo: .headline))
        Text(Vocabulary.agentsNew).font(AgnesTheme.font(size: 14, weight: .semibold, relativeTo: .subheadline))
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

/// One card in a band: glyph, name, status pill, role line, counts footer,
/// Chat (only with a usable slug), and the trailing control from
/// `AgentsBrowseModel.trailingControl(for:)`.
private struct AgentCardView: View {
  let card: AgentCard
  @ObservedObject var chat: ChatModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  /// Minor 10: a server-sent empty string is "no role" too, same as `nil` —
  /// `canChat` already treats an empty slug as absent for the same reason.
  private var roleText: String {
    let trimmed = card.role?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
    return trimmed.isEmpty ? Vocabulary.agentsNoRole : trimmed
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 8) {
      HStack(alignment: .top, spacing: AgnesTheme.compactSpacing) {
        Image(systemName: "person.crop.circle")
          .foregroundStyle(AgnesTheme.textMuted)
        VStack(alignment: .leading, spacing: 2) {
          Text(card.name ?? Vocabulary.agentsUntitled)
            .font(AgnesTheme.font(size: 14, weight: .medium, relativeTo: .subheadline))
            .foregroundStyle(AgnesTheme.text)
          statusPill
        }
        Spacer(minLength: 0)
        trailingControl
      }

      Text(roleText)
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
        // Minor 8: the slug lives behind `card.canChat`, so read it through
        // the same optional binding rather than force-unwrapping a second
        // property the compiler cannot tie back to that check.
        if card.canChat, let slug = card.slug {
          Button(Vocabulary.agentsChat) {
            Task { await app.openChat(agentSlug: slug, chat: chat) }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
        }
        if let deletePath = AgentsBrowseModel.deleteControl(for: card) {
          // Minor 7: this only opens a web page — it does not delete
          // anything itself, so it must not carry the destructive (red)
          // role, which would read as an immediate delete.
          Button {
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

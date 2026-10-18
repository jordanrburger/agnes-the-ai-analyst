import SwiftUI

struct ArtifactsView: View {
  @ObservedObject var model: ArtifactsModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  private static let hiddenPickerLabel = ""

  private var executable: URL? { app.executableURL }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
        header
        if !model.isEmptyCollection, model.availability != .needsUpdate, !model.isDisabledOnServer {
          toolbar
        }
        content
      }
      .frame(maxWidth: 1220, alignment: .leading)
      .padding(28)
      .frame(maxWidth: .infinity)
    }
    .background(AgnesTheme.canvas)
    .task(id: executable) {
      guard let executable else { return }
      await model.ensureLoaded(executable: executable)
    }
    .sheet(
      isPresented: Binding(
        get: { model.presentedRow != nil },
        set: { isPresented in
          if !isPresented { model.dismissDetail() }
        }
      )
    ) {
      ArtifactDetailSheet(model: model, app: app, account: account)
        .frame(minWidth: 680, idealWidth: 820, minHeight: 560, idealHeight: 720)
    }
  }

  private var header: some View {
    VStack(alignment: .leading, spacing: 14) {
      HStack(alignment: .firstTextBaseline) {
        Text(Vocabulary.railArtifacts)
          .font(AgnesTheme.pageTitleFont)
          .foregroundStyle(AgnesTheme.text)
        Spacer(minLength: 0)
        Button {
          WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.artifactsNew)
        } label: {
          HStack(spacing: 4) {
            Text(Vocabulary.artifactsNewArtifact)
            Image(systemName: "arrow.up.forward.square")
          }
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        .help(Vocabulary.opensInYourBrowser)
      }
      Picker(
        Self.hiddenPickerLabel,
        selection: Binding(
          get: { model.view },
          set: { next in
            guard let executable else { return }
            Task { await model.setView(next, executable: executable) }
          })
      ) {
        ForEach(ArtifactView.allCases) { view in
          Text(viewTitle(view)).tag(view)
        }
      }
      .pickerStyle(.segmented)
      .labelsHidden()
      .frame(maxWidth: 560)
      .accessibilityLabel(Vocabulary.artifactsViewsLabel)
    }
  }

  private func viewTitle(_ view: ArtifactView) -> String {
    guard let count = model.viewCounts[view] else { return view.title }
    return "\(view.title) (\(count))"
  }

  private var toolbar: some View {
    HStack(spacing: AgnesTheme.compactSpacing) {
      TextField(Vocabulary.artifactsSearchPlaceholder, text: $model.searchTerm)
        .textFieldStyle(.roundedBorder)
        .frame(maxWidth: 280)
        .onChange(of: model.searchTerm) { _, _ in
          guard let executable else { return }
          model.searchTermChanged(executable: executable)
        }
      Picker(
        Vocabulary.artifactsStatusLabel,
        selection: Binding(
          get: { model.status },
          set: { next in
            guard let executable else { return }
            Task { await model.setStatus(next, executable: executable) }
          })
      ) {
        ForEach(ArtifactStatusFilter.allCases) { status in
          Text(status.title).tag(status)
        }
      }
      .pickerStyle(.menu)
      .fixedSize()
      Picker(
        Vocabulary.artifactsSortLabel,
        selection: Binding(
          get: { model.sort },
          set: { next in
            guard let executable else { return }
            Task { await model.setSort(next, executable: executable) }
          })
      ) {
        ForEach(ArtifactSort.allCases) { sort in
          Text(sort.title).tag(sort)
        }
      }
      .pickerStyle(.menu)
      .fixedSize()
      if model.isLoading, model.hasLoaded {
        ProgressView().controlSize(.small)
      }
      Spacer(minLength: 0)
    }
  }

  @ViewBuilder
  private var content: some View {
    if model.availability == .needsUpdate {
      notice(title: Vocabulary.desktopUpdateCLI, lede: Vocabulary.artifactsUpdateCliLede) {
        Button(Vocabulary.artifactsOpenInBrowser) {
          WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.artifacts)
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
      }
    } else if model.isDisabledOnServer {
      notice(title: Vocabulary.artifactsUnavailable, lede: Vocabulary.artifactsUnavailableLede) {
        EmptyView()
      }
    } else if !model.hasLoaded {
      if let error = model.errorMessage {
        errorState(error)
      } else {
        ProgressView().frame(maxWidth: .infinity, minHeight: 240)
      }
    } else if model.rows.isEmpty {
      emptyState
    } else {
      if let error = model.errorMessage {
        Text(error)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.warnInk)
      }
      grid
    }
  }

  private func notice<Actions: View>(
    title: String, lede: String?, @ViewBuilder actions: () -> Actions
  ) -> some View {
    VStack(spacing: 10) {
      Text(title)
        .font(AgnesTheme.font(size: 16, weight: .semibold))
        .foregroundStyle(AgnesTheme.text)
        .multilineTextAlignment(.center)
        .frame(maxWidth: 520)
      if let lede {
        Text(lede)
          .font(AgnesTheme.bodyFont)
          .foregroundStyle(AgnesTheme.textSecondary)
          .multilineTextAlignment(.center)
          .frame(maxWidth: 460)
      }
      actions()
    }
    .frame(maxWidth: .infinity, minHeight: 280)
  }

  private func errorState(_ message: String) -> some View {
    notice(title: Vocabulary.artifactsLoadFailed, lede: message) {
      Button(Vocabulary.retryButton) {
        guard let executable else { return }
        Task { await model.refresh(executable: executable) }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
    }
  }

  @ViewBuilder
  private var emptyState: some View {
    if model.isNarrowed {
      let term = model.searchTerm.trimmingCharacters(in: .whitespacesAndNewlines)
      let message =
        term.isEmpty
        ? Vocabulary.artifactsNothingMatchesFilters(place: model.view.title)
        : Vocabulary.artifactsNothingMatches(term: term, place: model.view.title)
      notice(title: message, lede: nil) {
        HStack(spacing: AgnesTheme.compactSpacing) {
          if !term.isEmpty {
            Button(Vocabulary.artifactsClearSearch) {
              guard let executable else { return }
              Task { await model.clearSearch(executable: executable) }
            }
            .buttonStyle(AgnesSecondaryButtonStyle())
          }
          if model.status != .any {
            Button(Vocabulary.artifactsClearFilters) {
              guard let executable else { return }
              Task { await model.clearNarrowing(executable: executable) }
            }
            .buttonStyle(AgnesSecondaryButtonStyle())
          }
        }
      }
    } else {
      switch model.view {
      case .all, .mine:
        notice(
          title: model.view == .all ? Vocabulary.artifactsEmptyAll : Vocabulary.artifactsEmptyMine,
          lede: nil
        ) {
          Button {
            WebLinkOpener.open(webUrl: account.webUrl, path: Vocabulary.Path.artifactsNew)
          } label: {
            HStack(spacing: 4) {
              Text(Vocabulary.artifactsNewArtifact)
              Image(systemName: "arrow.up.forward.square")
            }
          }
          .buttonStyle(AgnesPrimaryButtonStyle())
          .help(Vocabulary.opensInYourBrowser)
        }
      case .shared:
        notice(title: Vocabulary.artifactsEmptyShared, lede: nil) {
          Button(Vocabulary.artifactsSeeAll) {
            guard let executable else { return }
            Task { await model.setView(.all, executable: executable) }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
        }
      case .watching:
        notice(title: Vocabulary.artifactsEmptyWatching, lede: nil) { EmptyView() }
      }
    }
  }

  private var grid: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
      LazyVGrid(
        columns: [GridItem(.adaptive(minimum: 260, maximum: 380), spacing: 14)], spacing: 14
      ) {
        ForEach(model.rows) { row in
          ArtifactCard(row: row) {
            guard let executable else { return }
            Task { await model.present(row, executable: executable) }
          }
        }
      }
      if model.hasMore {
        HStack(spacing: AgnesTheme.compactSpacing) {
          Button(Vocabulary.artifactsLoadMore) {
            guard let executable else { return }
            Task { await model.loadMore(executable: executable) }
          }
          .buttonStyle(AgnesSecondaryButtonStyle())
          .disabled(model.isLoadingMore)
          if model.isLoadingMore { ProgressView().controlSize(.small) }
          if let total = model.total {
            Text(Vocabulary.artifactsShownOfTotal(shown: model.rows.count, total: total))
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.textMuted)
          }
        }
        .frame(maxWidth: .infinity)
      }
    }
  }
}

struct ArtifactCard: View {
  let row: ArtifactRow
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      VStack(alignment: .leading, spacing: 8) {
        HStack(spacing: 6) {
          ArtifactStatusPill(status: row.status)
          Spacer(minLength: 0)
          if row.isWatched {
            Image(systemName: "eye")
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.action)
              .help(Vocabulary.artifactsViewWatching)
          }
        }
        Text(row.title)
          .font(AgnesTheme.font(size: 15, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
          .lineLimit(2)
          .multilineTextAlignment(.leading)
        if let summary = row.summary {
          Text(summary)
            .font(AgnesTheme.bodyFont)
            .foregroundStyle(AgnesTheme.textSecondary)
            .lineLimit(2)
            .multilineTextAlignment(.leading)
        }
        Spacer(minLength: 0)
        ArtifactChips(values: row.tags + row.topics)
        HStack(spacing: 8) {
          if let owner = row.ownerName {
            Text(owner)
              .font(AgnesTheme.metaFont)
              .foregroundStyle(AgnesTheme.textSecondary)
              .lineLimit(1)
          }
          if let access = row.access {
            ArtifactAccessLabel(access: access)
          }
          Spacer(minLength: 0)
          if let comments = row.openComments, comments > 0 {
            HStack(spacing: 3) {
              Image(systemName: "text.bubble")
              Text(String(comments))
            }
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.textMuted)
            .help(Vocabulary.artifactsOpenComments(count: comments))
          }
          if let updated = row.updatedAt {
            TimestampText(iso: updated)
          }
        }
      }
      .frame(maxWidth: .infinity, minHeight: 150, alignment: .topLeading)
      .agnesClickableCard(padding: 14)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

struct ArtifactStatusPill: View {
  let status: String

  var body: some View {
    let isFinal = status == "final"
    Text(isFinal ? Vocabulary.artifactsStatusFinal : Vocabulary.artifactsStatusDraft)
      .font(AgnesTheme.font(size: 11, weight: .semibold))
      .foregroundStyle(isFinal ? AgnesTheme.successInk : AgnesTheme.textSecondary)
      .padding(.horizontal, 7)
      .padding(.vertical, 2)
      .background(
        isFinal ? AgnesTheme.successBackground : AgnesTheme.surfaceSunken, in: Capsule())
  }
}

struct ArtifactAccessLabel: View {
  let access: ArtifactAccess

  var body: some View {
    HStack(spacing: 3) {
      Image(systemName: access.systemImage)
      Text(access.title)
    }
    .font(AgnesTheme.metaFont)
    .foregroundStyle(AgnesTheme.textMuted)
    .lineLimit(1)
  }
}

struct ArtifactChips: View {
  let values: [String]

  var body: some View {
    if !values.isEmpty {
      HStack(spacing: 4) {
        ForEach(Array(values.prefix(4).enumerated()), id: \.offset) { _, value in
          Text(value)
            .font(AgnesTheme.font(size: 11, weight: .medium))
            .foregroundStyle(AgnesTheme.selectedInk)
            .lineLimit(1)
            .padding(.horizontal, 6)
            .padding(.vertical, 1)
            .background(AgnesTheme.actionTint, in: Capsule())
        }
      }
    }
  }
}

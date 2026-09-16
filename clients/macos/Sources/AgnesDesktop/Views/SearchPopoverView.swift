import SwiftUI

/// The rail search field's result popover (spec 5.9): the web's grouped
/// list, a result opening natively or in the browser through
/// `AppModel.openSearchResult(_:webUrl:)`.
struct SearchPopoverView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      if app.searchError != nil {
        Text(Vocabulary.searchFailed)
          .font(.callout)
          .foregroundStyle(.orange)
          .padding(AgnesTheme.spacing)
      } else if let results = app.searchResults {
        if results.isEmpty {
          Text(Vocabulary.searchNoResults)
            .font(.callout)
            .foregroundStyle(AgnesTheme.textMuted)
            .padding(AgnesTheme.spacing)
        } else {
          ScrollView {
            VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
              ForEach(results.groups) { group in
                groupSection(group)
              }
            }
            .padding(.vertical, AgnesTheme.compactSpacing)
          }
          .frame(maxHeight: 360)
        }
      } else if app.isSearching {
        ProgressView()
          .padding(AgnesTheme.spacing)
      } else {
        // Review round 1, Minor 4: no error, no results and not currently
        // searching is the genuine idle/cleared state (e.g. the term was
        // reduced to whitespace) — a spinner here never resolves.
        Text(Vocabulary.railSearchPlaceholder)
          .font(.callout)
          .foregroundStyle(AgnesTheme.textMuted)
          .padding(AgnesTheme.spacing)
      }
    }
    .frame(width: 360, alignment: .leading)
  }

  private func groupSection(_ group: SearchGroup) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      Text(group.label)
        .font(.caption.weight(.semibold))
        .foregroundStyle(AgnesTheme.textMuted)
        .padding(.horizontal, AgnesTheme.spacing)
      ForEach(group.results) { result in
        resultRow(result)
      }
    }
  }

  /// Final review, I6: native when the server said so
  /// (`SearchResultRow.resolvedAction`, from the real `open` field), browser
  /// otherwise — the glyph and the disabled state share that same action so
  /// a row that truly has neither (an unrecognized `type` with no `path`
  /// fallback) is shown disabled with the browser-jump glyph's explanation,
  /// rather than a dead, unexplained click target.
  private func resultRow(_ result: SearchResultRow) -> some View {
    let action = result.resolvedAction
    return Button {
      app.openSearchResult(result, webUrl: account.webUrl)
    } label: {
      HStack(alignment: .top, spacing: AgnesTheme.compactSpacing) {
        VStack(alignment: .leading, spacing: 2) {
          Text(result.displayTitle)
            .font(AgnesTheme.font(size: 13, weight: .medium, relativeTo: .body))
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(1)
          if let subtitle = result.displaySubtitle {
            Text(subtitle)
              .font(.caption)
              .foregroundStyle(AgnesTheme.textMuted)
              .lineLimit(1)
          }
        }
        Spacer(minLength: 0)
        if case .nativeLibrary = action {
          // A native jump — no browser-jump glyph.
        } else {
          // Fix round 1, Minor 4: purely decorative — its meaning is already
          // carried by the `.help` tooltip and the row's own label, so a
          // screen reader should skip it rather than announce an unnamed
          // image alongside the real content.
          Image(systemName: "arrow.up.forward.app")
            .foregroundStyle(AgnesTheme.textMuted)
            .help(Vocabulary.opensInYourBrowser)
            .accessibilityHidden(true)
        }
      }
      .padding(.horizontal, AgnesTheme.spacing)
      .padding(.vertical, 6)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .disabled(action == .none)
  }
}

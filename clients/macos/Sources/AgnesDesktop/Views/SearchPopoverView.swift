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
      } else {
        ProgressView()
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

  private func resultRow(_ result: SearchResult) -> some View {
    let isBrowserResult = result.open.native == nil
    return Button {
      app.openSearchResult(result, webUrl: account.webUrl)
    } label: {
      HStack(alignment: .top, spacing: AgnesTheme.compactSpacing) {
        VStack(alignment: .leading, spacing: 2) {
          Text(result.title)
            .font(.system(size: 13, weight: .medium))
            .foregroundStyle(AgnesTheme.text)
            .lineLimit(1)
          if let subtitle = result.subtitle {
            Text(subtitle)
              .font(.caption)
              .foregroundStyle(AgnesTheme.textMuted)
              .lineLimit(1)
          }
        }
        Spacer(minLength: 0)
        if isBrowserResult {
          Image(systemName: "arrow.up.forward.app")
            .foregroundStyle(AgnesTheme.textMuted)
            .help(Vocabulary.opensInYourBrowser)
        }
      }
      .padding(.horizontal, AgnesTheme.spacing)
      .padding(.vertical, 6)
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
  }
}

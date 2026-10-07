import SwiftUI

/// The Library row-click detail sheet (spec 3.3): `library show <kind> <id>`
/// rendered with the same fields the web detail hero shows for that kind,
/// plus the structured access control, plus a browser jump to the web
/// detail page.
struct LibraryDetailSheet: View {
  @ObservedObject var model: LibraryBrowseModel
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel

  @Environment(\.dismiss) private var dismiss

  private var executable: URL? { app.executableURL }

  var body: some View {
    ScrollView {
      VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
        header
        if model.detail == nil, model.detailError == nil {
          ProgressView().frame(maxWidth: .infinity, minHeight: 160)
        } else if let error = model.detailError {
          Text(error).foregroundStyle(.orange)
        } else if let detail = model.detail {
          fields(detail)
        }
      }
      .padding(24)
    }
    .background(AgnesTheme.canvas)
  }

  @ViewBuilder
  private var header: some View {
    HStack(alignment: .top) {
      VStack(alignment: .leading, spacing: 4) {
        Text(model.detail?.name ?? model.presentedRow?.name ?? "")
          .font(AgnesTheme.font(size: 20, weight: .bold, relativeTo: .title2))
          .foregroundStyle(AgnesTheme.text)
        if let description = model.detail?.description {
          Text(description)
            .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
            .foregroundStyle(AgnesTheme.textSecondary)
        }
      }
      Spacer(minLength: 0)
      Button {
        dismiss()
      } label: {
        Image(systemName: "xmark.circle.fill")
      }
      .buttonStyle(.plain)
      .accessibilityLabel(Vocabulary.desktopSheetClose)
    }
  }

  @ViewBuilder
  private func fields(_ detail: LibraryDetail) -> some View {
    accessRow(detail)

    if let version = detail.version {
      field(Vocabulary.libraryDetailVersion, value: version)
    }
    if let tagline = detail.tagline {
      field(Vocabulary.libraryDetailTagline, value: tagline)
    }
    if !detail.useCases.isEmpty {
      list(Vocabulary.libraryDetailUseCases, items: detail.useCases)
    }
    if !detail.skills.isEmpty {
      list(Vocabulary.libraryDetailSkills, items: detail.skills)
    }
    if !detail.agents.isEmpty {
      list(Vocabulary.libraryDetailAgents, items: detail.agents)
    }
    if !detail.commands.isEmpty {
      list(Vocabulary.libraryDetailCommands, items: detail.commands)
    }
    if !detail.mcpServers.isEmpty {
      list(Vocabulary.libraryDetailMcpServers, items: detail.mcpServers)
    }
    if !detail.tables.isEmpty {
      list(Vocabulary.libraryDetailTables, items: detail.tables)
    }
    if let state = detail.state {
      field(Vocabulary.libraryDetailState, value: state)
    }
    if let url = detail.url {
      field(Vocabulary.libraryDetailUrl, value: url)
    }

    if let path = detail.detailPath {
      Button {
        WebLinkOpener.open(webUrl: account.webUrl, path: path)
      } label: {
        Text(Vocabulary.libraryOpenOnTheWeb)
      }
      .buttonStyle(AgnesSecondaryButtonStyle())
      .help(Vocabulary.opensInYourBrowser)
    }
  }

  @ViewBuilder
  private func accessRow(_ detail: LibraryDetail) -> some View {
    switch LibraryBrowseModel.cell(for: detail.access) {
    case .memberPill(let text):
      Label(text, systemImage: "lock.fill")
        .font(.callout)
        .foregroundStyle(AgnesTheme.textSecondary)
    case .addButton(let text):
      Button(text) {
        guard let executable, let row = model.presentedRow else { return }
        Task { await model.add(row, executable: executable) }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      .disabled(model.isMutating)
    case .locked(let text):
      Label(text, systemImage: "lock.fill")
        .font(.callout)
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }

  private func field(_ label: String, value: String) -> some View {
    VStack(alignment: .leading, spacing: 2) {
      Text(label).font(.caption.weight(.semibold)).foregroundStyle(AgnesTheme.textMuted)
      Text(value)
        .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
        .foregroundStyle(AgnesTheme.text)
    }
  }

  private func list(_ label: String, items: [String]) -> some View {
    VStack(alignment: .leading, spacing: 4) {
      Text(label).font(.caption.weight(.semibold)).foregroundStyle(AgnesTheme.textMuted)
      ForEach(items, id: \.self) { item in
        Text(item)
          .font(AgnesTheme.font(size: 13, weight: .regular, relativeTo: .body))
          .foregroundStyle(AgnesTheme.text)
      }
    }
  }
}

import SwiftUI

struct SpaceTiles: View {
  @Environment(\.dynamicTypeSize) private var typeSize
  let spaces: [ArtifactSummary]
  let low: Bool
  let origin: String
  @Binding var removing: String?
  let shown: (String) -> Bool
  let open: (ArtifactSummary) -> Void

  private var columns: [GridItem] {
    typeSize.isAccessibilitySize
      ? [GridItem(.flexible())] : [GridItem(.adaptive(minimum: 132), spacing: 10, alignment: .top)]
  }

  var body: some View {
    LazyVGrid(columns: columns, spacing: low ? 8 : 10) {
      ForEach(spaces) { space in
        SpaceTile(space: space, low: low && !typeSize.isAccessibilitySize, origin: origin, removing: $removing, shown: shown(space.id)) { open(space) }
      }
    }
  }
}

private struct SpaceTile: View {
  @Environment(AppModel.self) private var app
  @Environment(\.dynamicTypeSize) private var typeSize
  let space: ArtifactSummary
  let low: Bool
  let origin: String
  @Binding var removing: String?
  let shown: Bool
  let open: () -> Void

  var body: some View {
    let copy = app.offline.copy(space.id, origin: origin)
    let saving = app.offline.activity(space.id, origin: origin) == .saving
      || app.offline.spaceSave(space.id, origin: origin)?.isRunning == true
    Button(action: open) {
      Group {
        if low {
          VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: 6) {
              symbol
              Text(space.title).font(.subheadline.weight(.semibold)).foregroundStyle(Paper.text).lineLimit(1)
              Spacer(minLength: 0)
              mark(copy, saving: saving)
            }
            count
          }
        } else {
          VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 6) {
              symbol
              Spacer(minLength: 0)
              mark(copy, saving: saving)
            }
            Text(space.title)
              .font(.subheadline.weight(.semibold))
              .foregroundStyle(Paper.text)
              .multilineTextAlignment(.leading)
              .lineLimit(typeSize.isAccessibilitySize ? 8 : 2, reservesSpace: !typeSize.isAccessibilitySize)
            count
          }
        }
      }
      .padding(.horizontal, 12)
      .padding(.vertical, low ? 9 : 12)
      .frame(maxWidth: .infinity, alignment: .leading)
      .background(RoundedRectangle(cornerRadius: 16, style: .continuous).fill(shown ? Paper.actionTint : Paper.surface))
      .contentShape(RoundedRectangle(cornerRadius: 16, style: .continuous))
    }
    .buttonStyle(.plain)
    .accessibilityElement(children: .ignore)
    .accessibilityLabel(
      metaLine([
        space.title, PhoneText.space, space.memberCount.map(PhoneText.artifactCount),
        saving ? OfflineText.saving : copy.map(OfflineText.state),
      ]))
    .accessibilityAddTraits(shown ? [.isButton, .isSelected] : .isButton)
    .accessibilityAction { open() }
    .contextMenu { actions }
    .accessibilityActions { actions }
  }

  private var symbol: some View {
    Image(systemName: ItemKind.space.symbol)
      .font(.footnote)
      .foregroundStyle(Paper.kindPageMark)
      .accessibilityHidden(true)
  }

  @ViewBuilder
  private var count: some View {
    if let members = space.memberCount {
      Text(PhoneText.artifactCount(members)).font(.footnote).foregroundStyle(Paper.textMuted)
    }
  }

  @ViewBuilder
  private func mark(_ copy: OfflineCopy?, saving: Bool) -> some View {
    if saving {
      ProgressView().controlSize(.mini)
    } else if let copy {
      OfflineMark(copy: copy)
    }
  }

  private var actions: some View {
    ForEach(OfflineRowAction.available(space.id, origin: origin, library: app.offline), id: \.self) { action in
      Button(role: action == .remove ? .destructive : nil) {
        if action == .remove, app.offline.copy(space.id, origin: origin)?.manifest.kind == .manual {
          removing = space.id
        } else {
          action.perform(space.id, origin: origin, library: app.offline)
        }
      } label: {
        Label(action.title, systemImage: action.symbol)
      }
    }
  }
}

struct OfflineRemoval: ViewModifier {
  @Environment(AppModel.self) private var app
  @Binding var removing: String?
  let origin: String

  func body(content: Content) -> some View {
    let copy = removing.flatMap { app.offline.copy($0, origin: origin) }
    content.confirmationDialog(
      OfflineText.removeTitle(copy?.manifest.facts.title ?? ""),
      isPresented: Binding(get: { removing != nil }, set: { if !$0 { removing = nil } }), titleVisibility: .visible,
      presenting: removing
    ) { id in
      Button(OfflineText.remove, role: .destructive) { app.offline.remove(id, origin: origin) }
      Button(PhoneText.cancel, role: .cancel) {}
    } message: { _ in
      Text(copy?.manifest.index == nil ? OfflineText.removeMessage : OfflineText.removeListMessage)
    }
  }
}

extension View {
  func offlineRemoval(_ removing: Binding<String?>, origin: String) -> some View {
    modifier(OfflineRemoval(removing: removing, origin: origin))
  }
}

struct SpacesScreen: View {
  @Environment(AppModel.self) private var app
  let spaces: [ArtifactSummary]
  @Binding var name: String
  let model: ArtifactHomeModel
  let offline: Bool
  let onRefresh: () async -> Void
  let row: (ArtifactSummary) -> AnyView

  private var found: [ArtifactSummary] {
    let term = name.trimmingCharacters(in: .whitespacesAndNewlines)
    return term.isEmpty ? spaces : spaces.filter { $0.title.localizedStandardContains(term) }
  }

  var body: some View {
    PlacedList(key: "spaces") {
      List {
        Section {
          if found.isEmpty {
            ListMessage(
              title: nil, message: spaces.isEmpty ? PhoneText.spacesEmpty : PhoneText.noSpaceMatches,
              actionTitle: spaces.isEmpty ? nil : PhoneText.clearSearch
            ) { name = "" }
            .listRowBackground(Color.clear)
          }
          ForEach(found) { row($0) }
          if model.spacesFailure != nil, !offline, !app.servers.isAway(app.session?.origin) {
            ListNote(
              text: model.spacesComplete ? PhoneText.refreshFailed : PhoneText.moreFailed, actionTitle: PhoneText.tryAgain
            ) { Task { await onRefresh() } }
          } else if model.spacesLoading, !model.spacesComplete, !offline {
            SkeletonRow().listRowBackground(Paper.surface)
          }
        } footer: {
          if let date = model.spacesAt, offline || model.spacesFailure != nil {
            Text(PhoneText.asOf(OfflineText.stamp(date))).foregroundStyle(Paper.textMuted)
          }
        }
      }
      .listStyle(.insetGrouped)
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .serverBanner(shown: !offline || app.offline.network.reachable)
      .refreshable { await onRefresh() }
      .onServerReturn { Task { await onRefresh() } }
    }
    .navigationTitle(PhoneText.spacesTitle)
    .navigationBarTitleDisplayMode(.inline)
    .searchable(text: $name, prompt: PhoneText.searchSpaces)
  }
}

struct RecentScreen: View {
  @Environment(AppModel.self) private var app
  let entries: [RecentEntry]
  let model: ArtifactHomeModel
  let offline: Bool
  let onMore: () async -> Void
  let onRefresh: () async -> Void
  let row: (RecentEntry) -> AnyView

  var body: some View {
    PlacedList(key: "recent") {
      List {
        if entries.isEmpty {
          ListMessage(title: nil, message: PhoneText.recentEmpty).listRowBackground(Color.clear)
        }
        ForEach(RecentDay.grouped(entries)) { day in
          Section {
            ForEach(day.entries) { entry in row(entry).id("recent:" + entry.id) }
          } header: {
            Text(day.title()).foregroundStyle(Paper.textMuted).textCase(nil)
          }
        }
        if model.recentFailure != nil, !offline, !app.servers.isAway(app.session?.origin) {
          ListNote(text: PhoneText.refreshFailed, actionTitle: PhoneText.tryAgain) { Task { await onRefresh() } }
        }
        if model.recentMoreFailure != nil, !offline {
          ListNote(text: PhoneText.moreFailed, actionTitle: PhoneText.tryAgain) { Task { await onMore() } }
        } else if let cursor = model.recentCursor, !offline {
          SkeletonRow().listRowBackground(Paper.surface).task(id: cursor) { await onMore() }
        }
        if model.recentFailure != nil || offline, let date = model.recentAt {
          Text(PhoneText.asOf(OfflineText.stamp(date)))
            .font(.footnote)
            .foregroundStyle(Paper.textMuted)
            .listRowBackground(Color.clear)
        }
      }
      .listStyle(.insetGrouped)
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .serverBanner(shown: !offline || app.offline.network.reachable)
      .refreshable { await onRefresh() }
      .onServerReturn { Task { await onRefresh() } }
    }
    .navigationTitle(PhoneText.recentTitle)
    .navigationBarTitleDisplayMode(.inline)
  }
}

struct ContinuePreview: View {
  let entry: RecentEntry
  let loader: CoverLoader?
  let copy: OfflineCopy?
  let open: () -> Void

  var body: some View {
    GeometryReader { proxy in
      ScrollView {
        VStack(alignment: .leading, spacing: 14) {
          Text(PhoneText.continueTitle)
            .font(.footnote.weight(.semibold))
            .foregroundStyle(Paper.textMuted)
            .accessibilityAddTraits(.isHeader)
          HStack(alignment: .top, spacing: 12) {
            CoverTile(loader: loader, coverURL: entry.coverURL, kind: entry.isSpace ? .space : .page)
            Spacer(minLength: 0)
            if let copy { OfflineMark(copy: copy) }
          }
          Text(entry.title).font(.title2.weight(.semibold)).foregroundStyle(Paper.text)
          Text(entry.meta).font(.subheadline).foregroundStyle(Paper.textSecondary)
          if entry.changed {
            Text(PhoneText.updatedSinceOpened).font(.subheadline.weight(.medium)).foregroundStyle(Paper.action)
          }
          Button(action: open) {
            Text(PhoneText.continueReading).font(.headline).frame(maxWidth: .infinity).padding(.vertical, 4)
          }
          .buttonStyle(.borderedProminent)
          .tint(Paper.actionFill)
          .foregroundStyle(Paper.actionInk)
        }
        .padding(20)
        .frame(maxWidth: 420, alignment: .leading)
        .background(RoundedRectangle(cornerRadius: 20, style: .continuous).fill(Paper.surface))
        .padding(24)
        .frame(maxWidth: .infinity, minHeight: proxy.size.height)
      }
    }
    .background(Paper.canvas.ignoresSafeArea())
  }
}

struct ArtifactListHeader: View {
  @Binding var view: ArtifactView
  let views: [ArtifactView]
  let locked: Bool
  let server: Bool
  @Binding var sort: ArtifactSort
  let sorts: [ArtifactSort]
  let filters: ArtifactFilters
  let removeFilter: (ArtifactFilterKind) -> Void
  let openFilters: () -> Void

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      ViewThatFits(in: .horizontal) {
        HStack(spacing: 4) {
          viewMenu
          Spacer(minLength: 8)
          controls
        }
        VStack(alignment: .leading, spacing: 0) {
          viewMenu
          HStack(spacing: 4) { controls }
        }
      }
      if server, !filters.isEmpty { FilterChips(filters: filters, remove: removeFilter) }
    }
    .textCase(nil)
    .buttonStyle(.plain)
  }

  @ViewBuilder
  private var viewMenu: some View {
    if locked {
      Text(view.title)
        .font(.headline)
        .foregroundStyle(Paper.text)
        .frame(minHeight: 44)
        .accessibilityAddTraits(.isHeader)
    } else {
      Menu {
        Picker(PhoneText.scopePicker, selection: $view) {
          ForEach(views) { Text($0.title).tag($0) }
        }
      } label: {
        HStack(spacing: 6) {
          Text(view.title).font(.headline).lineLimit(1)
          Image(systemName: "chevron.up.chevron.down").font(.footnote.weight(.semibold)).accessibilityHidden(true)
        }
        .foregroundStyle(Paper.text)
        .frame(minHeight: 44)
        .contentShape(Rectangle())
      }
      .accessibilityLabel(PhoneText.scopePicker)
      .accessibilityValue(view.title)
    }
  }

  @ViewBuilder
  private var controls: some View {
    if server {
      Menu {
        Picker(PhoneText.sortMenu, selection: $sort) {
          ForEach(sorts) { Text($0.title).tag($0) }
        }
      } label: {
        Image(systemName: "arrow.up.arrow.down")
          .font(.body)
          .foregroundStyle(Paper.action)
          .frame(minWidth: 44, minHeight: 44)
          .contentShape(Rectangle())
      }
      .accessibilityLabel(PhoneText.sortMenu)
      .accessibilityValue(sort.title)
      .accessibilityHint(PhoneText.sortHint)
      Button(action: openFilters) {
        HStack(spacing: 4) {
          Image(systemName: filters.count > 0 ? "line.3.horizontal.decrease.circle.fill" : "line.3.horizontal.decrease.circle")
          if filters.count > 0 { Text(verbatim: String(filters.count)).font(.subheadline.weight(.semibold)) }
        }
        .font(.body)
        .foregroundStyle(Paper.action)
        .frame(minWidth: 44, minHeight: 44)
        .contentShape(Rectangle())
      }
      .accessibilityElement(children: .ignore)
      .accessibilityAddTraits(.isButton)
      .accessibilityLabel(PhoneText.filterCount(filters.count))
      .accessibilityAction { openFilters() }
    }
  }
}

struct FilterChips: View {
  let filters: ArtifactFilters
  let remove: (ArtifactFilterKind) -> Void

  var body: some View {
    ChipFlow(spacing: 8) {
      ForEach(filters.chosen) { kind in
        let value = filters[kind]?.title ?? ""
        Button {
          remove(kind)
        } label: {
          HStack(spacing: 6) {
            Text(value).lineLimit(1)
            Image(systemName: "xmark").font(.caption2.weight(.bold)).accessibilityHidden(true)
          }
          .font(.footnote.weight(.medium))
          .foregroundStyle(Paper.action)
          .padding(.horizontal, 12)
          .padding(.vertical, 7)
          .background(Capsule().fill(Paper.actionTint))
          .frame(minHeight: 44)
          .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(PhoneText.removeFilter(kind.title, value))
      }
    }
  }
}

struct ChipFlow: Layout {
  let spacing: CGFloat

  func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
    let frames = place(subviews, width: proposal.width ?? .infinity)
    return CGSize(
      width: proposal.width ?? frames.map(\.maxX).max() ?? 0, height: frames.map(\.maxY).max() ?? 0)
  }

  func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
    for (view, frame) in zip(subviews, place(subviews, width: bounds.width)) {
      view.place(
        at: CGPoint(x: bounds.minX + frame.minX, y: bounds.minY + frame.minY), proposal: ProposedViewSize(frame.size))
    }
  }

  private func place(_ subviews: Subviews, width: CGFloat) -> [CGRect] {
    var x: CGFloat = 0
    var y: CGFloat = 0
    var row: CGFloat = 0
    return subviews.map { view in
      let ideal = view.sizeThatFits(.unspecified)
      let size = CGSize(width: min(ideal.width, width), height: ideal.height)
      if x > 0, x + size.width > width {
        x = 0
        y += row
        row = 0
      }
      defer {
        x += size.width + spacing
        row = max(row, size.height)
      }
      return CGRect(origin: CGPoint(x: x, y: y), size: size)
    }
  }
}

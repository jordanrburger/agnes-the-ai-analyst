import AgnesCore
import SwiftUI

struct HomeTab: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  let revision: Int
  let appsAvailable: Bool
  let loader: CoverLoader?

  var body: some View {
    Group {
      if app.needsYouOpen {
        NeedsYouView(session: session, revision: revision, onClose: close)
          .transition(.move(edge: .trailing))
      } else {
        HomeView(session: session, appsAvailable: appsAvailable, loader: loader)
          .transition(.move(edge: .leading))
      }
    }
    .animation(.easeOut(duration: 0.25), value: app.needsYouOpen)
  }

  private func close() {
    app.needsYouOpen = false
  }
}

enum HomeSheet: String, Identifiable {
  case apps
  case more

  var id: String { rawValue }
}

struct BriefTarget: Identifiable, Equatable {
  let kind: DayKind
  let item: DayItem

  var id: String { "\(kind.rawValue):\(item.id)" }
}

struct HomeView: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  let appsAvailable: Bool
  let loader: CoverLoader?
  @State private var home: HomeModel?
  @State private var path: [ScreenRoute] = []
  @State private var opener = ArtifactLinkOpener()
  @State private var confirmingSignOut = false
  @State private var signingOut = false
  @State private var sheet: HomeSheet?
  @State private var briefing: BriefTarget?
  @State private var composing = false
  @State private var viewport: CGRect?

  static let cardsShown = 3

  var body: some View {
    ListDetailView(path: $path, firstRow: nil, emptyText: PhoneText.pickHome, emptySymbol: "house") {
      List {
        OtherServersSection()
        needsYouSection
        if let home {
          numbersSection(home)
          todaySection(home)
        }
      }
      .listStyle(.insetGrouped)
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .onGeometryChange(for: CGRect.self) { proxy in
        let frame = proxy.frame(in: .global)
        let insets = proxy.safeAreaInsets
        return CGRect(
          x: frame.minX, y: frame.minY + insets.top, width: frame.width,
          height: max(0, frame.height - insets.top - insets.bottom))
      } action: { rect in
        viewport = rect
        home?.setViewport(rect)
      }
      .navigationTitle(PhoneText.homeTitle)
      .refreshable { await refresh() }
      .task(id: app.loginRevision) {
        adoptModel()
        await refresh()
      }
      .onServerReturn(visible: app.tab == .home) { Task { await refresh() } }
      .toolbar {
        ToolbarItem(placement: .topBarLeading) { homeMenu }
        AccountToolbar(session: session, confirmingSignOut: $confirmingSignOut, signingOut: signingOut)
      }
      .overlay(alignment: .top) {
        if opener.resolving { ResolvingBadge() }
      }
      .floatingAgnes { composing = $0 }
    } detail: { route in
      if let api = app.api, case .artifact(let artifact) = route {
        ArtifactScreen(route: artifact, api: api)
      }
    }
    .environment(\.pushArtifact) { route in path.append(.artifact(route)) }
    .onChange(of: unobscured, initial: true) { _, _ in syncUnobscured() }
    .tint(Paper.action)
    .signOutConfirmation(isPresented: $confirmingSignOut, signingOut: $signingOut)
    .sheet(item: $sheet) { sheet in
      switch sheet {
      case .apps: AppListView(session: session, loader: loader)
      case .more: MoreView(session: session)
      }
    }
    .sheet(item: $briefing) { target in
      if let home { DayBriefSheet(target: target, home: home) }
    }
    .onDisappear {
      opener.cancel()
      home?.setUnobscured(false)
    }
  }

  private var homeMenu: some View {
    Menu {
      if appsAvailable {
        Button {
          sheet = .apps
        } label: {
          Label(PhoneText.appsTitle, systemImage: "square.grid.2x2")
        }
      }
      Button {
        sheet = .more
      } label: {
        Label(PhoneText.moreTitle, systemImage: "ellipsis.circle")
      }
    } label: {
      Image(systemName: "square.grid.2x2")
    }
    .accessibilityLabel(PhoneText.homeMenu)
  }

  private func adoptModel() {
    if let home, home.belongs(to: app) { return }
    home?.retire()
    home = HomeModel.make(for: app, viewport: viewport)
    syncUnobscured()
  }

  private var unobscured: Bool {
    app.sceneActive && app.tab == .home && !app.needsYouOpen && sheet == nil && briefing == nil && !composing
      && !confirmingSignOut && !app.push.explainerVisible && !app.addingServer
  }

  private func syncUnobscured() {
    home?.setUnobscured(unobscured)
  }

  private func refresh() async {
    adoptModel()
    async let needsYou: Void = app.refreshNeedsYou()
    async let sections: Void = home?.refresh() ?? ()
    _ = await (needsYou, sections)
  }

  @ViewBuilder
  private var needsYouSection: some View {
    let model = app.needsYou
    Section {
      switch model.phase {
      case .loading:
        ForEach(0..<2, id: \.self) { _ in SkeletonRow().listRowBackground(Paper.surface) }
      case .failed(let message):
        LoadFailure(message: message) { Task { await app.refreshNeedsYou() } }
          .listRowBackground(Color.clear)
      case .loaded:
        if model.items.isEmpty {
          Text(PhoneText.nothingWaiting)
            .font(.subheadline)
            .foregroundStyle(Paper.textMuted)
            .listRowBackground(Paper.surface)
        } else {
          ForEach(model.items.prefix(Self.cardsShown)) { item in
            Button {
              NeedsYouOpening.act(on: item, app: app, opener: opener) { route in path = [.artifact(route)] }
            } label: {
              NeedsYouRowView(
                item: item, external: NeedsYouOpening.opensInSafari(item, app: app), isNew: model.isNew(item),
                compact: true)
            }
            .listRowBackground(Paper.surface)
          }
          Button {
            app.needsYouOpen = true
          } label: {
            HStack {
              Text(PhoneText.showAllNeedsYou)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(Paper.action)
              Spacer(minLength: 8)
              Image(systemName: "chevron.right")
                .font(.footnote.weight(.semibold))
                .foregroundStyle(Paper.textMuted)
                .accessibilityHidden(true)
            }
            .contentShape(Rectangle())
          }
          .listRowBackground(Paper.surface)
        }
      }
    } header: {
      Text(PhoneText.needsYouTitle).foregroundStyle(Paper.textMuted)
    }
  }

  @ViewBuilder
  private func numbersSection(_ home: HomeModel) -> some View {
    let section = home.numbers
    if !section.hidden {
      Section {
        if let value = section.value {
          if value.numbers.isEmpty, value.findings.isEmpty {
            Text(PhoneText.noMonitored)
              .font(.subheadline)
              .foregroundStyle(Paper.textMuted)
              .listRowBackground(Paper.surface)
          }
          ForEach(value.numbers) { number in
            WatchedNumberRow(number: number).listRowBackground(Paper.surface)
          }
          ForEach(value.findings) { finding in
            FindingRow(finding: finding)
              .listRowBackground(Paper.surface)
              .onGeometryChange(for: CGRect.self) { $0.frame(in: .global) } action: { home.findingFrame(finding, $0) }
              .onDisappear { home.findingFrame(finding, nil) }
          }
        } else if case .failed(let message) = section.load {
          LoadFailure(message: message) { Task { await home.loadNumbers() } }
            .listRowBackground(Color.clear)
        } else {
          SkeletonRow().listRowBackground(Paper.surface)
        }
      } header: {
        Text(PhoneText.monitoredTitle).foregroundStyle(Paper.textMuted)
      } footer: {
        CachedNote(section: section)
      }
    }
  }

  @ViewBuilder
  private func todaySection(_ home: HomeModel) -> some View {
    if !home.meetings.hidden || !home.tasks.hidden {
      Section {
        dayRows(.meetings, home.meetings, home: home)
        dayRows(.tasks, home.tasks, home: home)
      } header: {
        Text(PhoneText.todayTitle).foregroundStyle(Paper.textMuted)
      }
    }
  }

  @ViewBuilder
  private func dayRows(_ kind: DayKind, _ section: HomeSection<DayFeed>, home: HomeModel) -> some View {
    if !section.hidden {
      if let feed = section.value {
        switch feed.state {
        case .ready:
          if feed.items.isEmpty {
            DayLine(kind: kind, text: kind == .meetings ? PhoneText.noMeetingsLeft : PhoneText.noOpenIssues)
          } else {
            ForEach(feed.items.prefix(DayFeed.maxShown)) { item in
              Button {
                briefing = BriefTarget(kind: kind, item: item)
              } label: {
                DayRow(kind: kind, item: item)
              }
              .listRowBackground(Paper.surface)
            }
          }
        case .notConnected, .expired:
          DayLine(
            kind: kind, text: feed.state == .expired ? PhoneText.dayExpired(kind) : PhoneText.dayNotConnected(kind),
            action: PhoneText.connectOnWeb
          ) { openWebHome() }
        case .unavailable:
          DayLine(kind: kind, text: PhoneText.dayUnavailable(kind))
        case .error:
          DayLine(kind: kind, text: feed.message ?? PhoneText.dayFailed(kind))
        }
        if case .failed(let message) = section.load, feed.state == .ready {
          DayLine(kind: kind, text: message)
        }
        if section.isStale, let at = section.loadedAt, let when = RelativeStamp.text(date: at) {
          Text(PhoneText.lastLoaded(when))
            .font(.caption)
            .foregroundStyle(Paper.textMuted)
            .listRowBackground(Paper.surface)
        }
      } else if case .failed = section.load {
        DayLine(kind: kind, text: PhoneText.dayFailed(kind), action: PhoneText.retry) {
          Task { await home.loadDay(kind) }
        }
      } else {
        SkeletonRow().listRowBackground(Paper.surface)
      }
    }
  }

  private func openWebHome() {
    if let url = app.api?.resolve(PhoneText.homeWebPath) { HandOffs.shared.open(url) }
  }
}

private struct CachedNote<Value: Equatable & Sendable>: View {
  let section: HomeSection<Value>

  var body: some View {
    if section.isStale, let at = section.loadedAt, let when = RelativeStamp.text(date: at) {
      Text(PhoneText.lastLoaded(when)).foregroundStyle(Paper.textMuted)
    }
  }
}

struct WatchedNumberRow: View {
  let number: WatchedNumber

  var body: some View {
    VStack(alignment: .leading, spacing: 4) {
      HStack(alignment: .firstTextBaseline, spacing: 8) {
        Text(number.name)
          .font(.subheadline)
          .foregroundStyle(Paper.textSecondary)
          .lineLimit(2)
        Spacer(minLength: 8)
        if let value = number.value, number.status != .unavailable {
          Text(HomeFormat.value(value, unit: number.unit))
            .font(.headline.monospacedDigit())
            .foregroundStyle(number.status == .stale ? Paper.textMuted : Paper.text)
        } else {
          Text(number.status == .pending ? PhoneText.numberNotYet : PhoneText.numberUnavailable)
            .font(.subheadline)
            .foregroundStyle(Paper.textMuted)
        }
      }
      HStack(spacing: 6) {
        if let change = number.change, number.status != .unavailable {
          Text(HomeFormat.change(change, unit: number.unit))
            .font(.caption.weight(.semibold).monospacedDigit())
            .foregroundStyle(Paper.textSecondary)
        }
        Text(
          metaLine([
            number.status == .stale ? PhoneText.numberStale : nil, number.period, number.source,
            RelativeStamp.text(number.refreshedAt),
          ])
        )
        .font(.caption)
        .foregroundStyle(Paper.textMuted)
        .lineLimit(1)
      }
    }
    .padding(.vertical, 2)
    .accessibilityElement(children: .combine)
  }
}

struct FindingRow: View {
  let finding: FindingLine

  var body: some View {
    HStack(alignment: .top, spacing: 10) {
      Image(systemName: "exclamationmark.circle")
        .foregroundStyle(Paper.warnInk)
        .accessibilityHidden(true)
      VStack(alignment: .leading, spacing: 2) {
        Text(finding.headline)
          .font(.subheadline)
          .foregroundStyle(Paper.text)
          .lineLimit(1)
        Text(metaLine([PhoneText.newFinding, finding.severity?.capitalized]))
          .font(.caption)
          .foregroundStyle(Paper.textMuted)
      }
    }
    .accessibilityElement(children: .combine)
  }
}

private struct DayRow: View {
  let kind: DayKind
  let item: DayItem

  var body: some View {
    HStack(alignment: .top, spacing: 12) {
      Image(systemName: kind == .meetings ? "calendar" : "checklist")
        .foregroundStyle(Paper.action)
        .frame(width: 24)
        .accessibilityHidden(true)
      VStack(alignment: .leading, spacing: 2) {
        Text(item.title)
          .font(.subheadline.weight(.semibold))
          .foregroundStyle(Paper.text)
          .lineLimit(2)
        if let line = DayTime.line(item, kind: kind), !line.isEmpty {
          Text(line)
            .font(.caption)
            .foregroundStyle(Paper.textMuted)
            .lineLimit(1)
        }
      }
      Spacer(minLength: 0)
    }
    .contentShape(Rectangle())
    .accessibilityElement(children: .combine)
  }
}

private struct DayLine: View {
  let kind: DayKind
  let text: String
  var action: String?
  var perform: (() -> Void)?

  var body: some View {
    HStack(spacing: 12) {
      Image(systemName: kind == .meetings ? "calendar" : "checklist")
        .foregroundStyle(Paper.textMuted)
        .frame(width: 24)
        .accessibilityHidden(true)
      Text(text)
        .font(.subheadline)
        .foregroundStyle(Paper.textMuted)
      Spacer(minLength: 8)
      if let action, let perform {
        Button(action, action: perform)
          .font(.subheadline.weight(.semibold))
          .buttonStyle(.borderless)
      }
    }
    .listRowBackground(Paper.surface)
  }
}

struct DayBriefSheet: View {
  @Environment(AppModel.self) private var app
  @Environment(\.dismiss) private var dismiss
  let target: BriefTarget
  let home: HomeModel
  @State private var model: DayBriefModel
  @State private var round = 0

  init(target: BriefTarget, home: HomeModel) {
    self.target = target
    self.home = home
    _model = State(initialValue: DayBriefModel(kind: target.kind, item: target.item))
  }

  var body: some View {
    NavigationStack {
      List {
        Section {
          VStack(alignment: .leading, spacing: 4) {
            Text(target.item.title)
              .font(.headline)
              .foregroundStyle(Paper.text)
            if let line = DayTime.line(target.item, kind: target.kind), !line.isEmpty {
              Text(line).font(.subheadline).foregroundStyle(Paper.textMuted)
            }
          }
          .listRowBackground(Paper.surface)
          if let raw = target.item.url, let url = URL(string: raw), url.scheme?.lowercased() == "https" {
            Button {
              HandOffs.shared.open(url)
            } label: {
              Label(PhoneText.openInSafari, systemImage: "safari")
            }
            .listRowBackground(Paper.surface)
          }
        }
        Section {
          content
        }
      }
      .listStyle(.insetGrouped)
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .navigationTitle(PhoneText.briefTitle)
      .navigationBarTitleDisplayMode(.inline)
      .toolbar {
        ToolbarItem(placement: .confirmationAction) {
          Button(PhoneText.done) { dismiss() }
        }
      }
      .task(id: round) {
        let api = app.api
        await model.load(home) { if let api { app.expire(rejecting: api) } }
      }
    }
    .tint(Paper.action)
    .presentationDetents([.medium, .large])
  }

  @ViewBuilder
  private var content: some View {
    switch model.phase {
    case .loading:
      HStack(spacing: 10) {
        ProgressView()
        Text(PhoneText.preparingBrief).foregroundStyle(Paper.textMuted)
      }
      .listRowBackground(Paper.surface)
    case .limited(let seconds):
      calm(PhoneText.briefLimited(seconds), retry: true)
    case .failed(let message):
      calm(message, retry: true)
    case .ready(let brief):
      ready(brief)
    }
  }

  @ViewBuilder
  private func ready(_ brief: DayBrief) -> some View {
    switch brief.state {
    case "ready":
      if brief.nothingNew || brief.bullets.isEmpty {
        calm(PhoneText.nothingNew, retry: false)
      } else {
        ForEach(brief.bullets) { bullet in
          VStack(alignment: .leading, spacing: 6) {
            Text(bullet.text)
              .font(.body)
              .foregroundStyle(Paper.text)
            ForEach(bullet.sources) { source in
              if let raw = source.url, let url = URL(string: raw), url.scheme?.lowercased() == "https" {
                Button {
                  HandOffs.shared.open(url)
                } label: {
                  Label(source.label, systemImage: "link").font(.caption)
                }
                .buttonStyle(.borderless)
              } else {
                Label(source.label, systemImage: "doc.plaintext")
                  .font(.caption)
                  .foregroundStyle(Paper.textMuted)
              }
            }
          }
          .padding(.vertical, 2)
          .listRowBackground(Paper.surface)
        }
      }
      if let prepared = RelativeStamp.text(brief.preparedAt) {
        Text(PhoneText.preparedAt(prepared))
          .font(.caption)
          .foregroundStyle(Paper.textMuted)
          .listRowBackground(Color.clear)
      }
    case "not_found":
      calm(PhoneText.briefGone, retry: false)
    case "not_configured":
      calm(PhoneText.briefNotConfigured, retry: false)
    case "not_connected":
      calm(PhoneText.dayNotConnected(target.kind), retry: false)
    case "expired":
      calm(PhoneText.dayExpired(target.kind), retry: false)
    case "unavailable":
      calm(PhoneText.dayUnavailable(target.kind), retry: false)
    default:
      calm(brief.message ?? PhoneText.briefFailed, retry: true)
    }
  }

  private func calm(_ text: String, retry: Bool) -> some View {
    VStack(alignment: .leading, spacing: 8) {
      Text(text)
        .font(.subheadline)
        .foregroundStyle(Paper.textSecondary)
      if retry {
        Button(PhoneText.tryAgain) { round += 1 }
          .buttonStyle(.borderless)
      }
    }
    .listRowBackground(Paper.surface)
  }
}

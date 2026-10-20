import AgnesCore
import AppKit
import SwiftUI

@MainActor
final class CLILogObserver: ObservableObject {
  @Published private(set) var entries: [CLILogEntry] = []
  @Published private(set) var captureEndsAt: Date?

  private let log: CLIInvocationLog
  private var observation: UUID?

  init(log: CLIInvocationLog = .shared) {
    self.log = log
    reload()
    observation = log.observe { [weak self] in
      Task { @MainActor [weak self] in self?.reload() }
    }
  }

  deinit {
    if let observation { log.removeObserver(observation) }
  }

  func reload() {
    entries = log.snapshot()
    captureEndsAt = log.captureEndsAt
  }

  func setCapturing(_ enabled: Bool) {
    log.setCapturingResponses(enabled)
  }

  func clear() {
    log.clear()
  }

  var runningCount: Int { entries.filter { $0.outcome == .running }.count }
}

enum ExpertTab: String, CaseIterable, Identifiable {
  case cliLog
  case environment
  case chatProtocol
  case diagnostics

  var id: String { rawValue }

  var title: String {
    switch self {
    case .cliLog: Vocabulary.desktopExpertTabCliLog
    case .environment: Vocabulary.desktopExpertTabEnvironment
    case .chatProtocol: Vocabulary.desktopExpertTabChatProtocol
    case .diagnostics: Vocabulary.desktopExpertTabDiagnostics
    }
  }
}

@MainActor
enum ExpertFormatting {
  static func outcomeTitle(_ outcome: CLILogEntry.Outcome) -> String {
    switch outcome {
    case .running: Vocabulary.desktopExpertOutcomeRunning
    case .ok: Vocabulary.desktopExpertOutcomeOk
    case .failed: Vocabulary.desktopExpertOutcomeFailed
    case .cancelled: Vocabulary.desktopExpertOutcomeCancelled
    case .timedOut: Vocabulary.desktopExpertOutcomeTimedOut
    }
  }

  static func outcomeColor(_ outcome: CLILogEntry.Outcome) -> Color {
    switch outcome {
    case .running: AgnesTheme.infoInk
    case .ok: AgnesTheme.successInk
    case .failed, .timedOut: AgnesTheme.dangerInk
    case .cancelled: AgnesTheme.textMuted
    }
  }

  static func milliseconds(_ interval: TimeInterval) -> String {
    Vocabulary.desktopExpertMilliseconds(ms: Int((interval * 1000).rounded()))
  }

  static func milliseconds(_ duration: Duration) -> String {
    let parts = duration.components
    let ms = parts.seconds * 1000 + parts.attoseconds / 1_000_000_000_000_000
    return Vocabulary.desktopExpertMilliseconds(ms: ms)
  }

  static func capabilityTitle(_ state: CapabilityState) -> String {
    switch state {
    case .on: Vocabulary.desktopExpertCapabilityOn
    case .off: Vocabulary.desktopExpertCapabilityOff
    case .unknown: Vocabulary.desktopExpertCapabilityUnknown
    }
  }

  static let ageFormatter: DateComponentsFormatter = {
    let formatter = DateComponentsFormatter()
    formatter.unitsStyle = .abbreviated
    formatter.maximumUnitCount = 2
    formatter.allowedUnits = [.day, .hour, .minute, .second]
    return formatter
  }()

  static func age(of date: Date?, now: Date) -> String {
    guard let date else { return Vocabulary.desktopExpertEnvNever }
    let elapsed = max(0, now.timeIntervalSince(date))
    let text = ageFormatter.string(from: elapsed) ?? ""
    return elapsed > RefreshCoordinator.visibleRefreshInterval * 2
      ? Vocabulary.desktopExpertEnvStale(age: text) : Vocabulary.desktopExpertEnvFresh(age: text)
  }

  static var appVersion: String {
    let info = Bundle.main.infoDictionary
    let short = info?["CFBundleShortVersionString"] as? String
    let build = info?["CFBundleVersion"] as? String
    switch (short, build) {
    case (let short?, let build?): return "\(short) (\(build))"
    case (let short?, nil): return short
    default: return Vocabulary.desktopExpertEnvUnknown
    }
  }
}

struct ExpertWindowContent: View {
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @ObservedObject var account: AccountModel
  let workspace: WorkspaceModels
  @Environment(\.dismissWindow) private var dismissWindow
  @State private var tab = ExpertTab.cliLog

  var body: some View {
    Group {
      if app.isDeveloperModeEnabled {
        VStack(spacing: 0) {
          Picker(selection: $tab) {
            ForEach(ExpertTab.allCases) { Text($0.title).tag($0) }
          } label: {
            EmptyView()
          }
          .pickerStyle(.segmented)
          .labelsHidden()
          .padding(AgnesTheme.spacing)
          Divider().overlay(AgnesTheme.border)
          switch tab {
          case .cliLog: ExpertCLILogView()
          case .environment:
            ExpertEnvironmentView(app: app, account: account, workspace: workspace)
          case .chatProtocol: ExpertChatProtocolView(app: app, chat: chat)
          case .diagnostics: ExpertDiagnosticsView(app: app, account: account)
          }
        }
        .background(AgnesTheme.canvas)
      } else {
        Color.clear
          .onAppear { dismissWindow(id: AgnesWindowMetrics.expertWindowID) }
      }
    }
    .frame(
      minWidth: AgnesWindowMetrics.expertMinWidth, minHeight: AgnesWindowMetrics.expertMinHeight)
  }
}

struct ExpertCLILogView: View {
  @StateObject private var observer = CLILogObserver()
  @State private var outcomeFilter: CLILogEntry.Outcome?
  @State private var commandFilter = ""
  @State private var selection: CLILogEntry.ID?

  private var filtered: [CLILogEntry] {
    let term = commandFilter.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    return observer.entries.reversed().filter { entry in
      (outcomeFilter == nil || entry.outcome == outcomeFilter)
        && (term.isEmpty || entry.operation.lowercased().contains(term))
    }
  }

  var body: some View {
    VStack(alignment: .leading, spacing: 0) {
      toolbar
      Divider().overlay(AgnesTheme.border)
      HStack(spacing: 0) {
        if filtered.isEmpty {
          Text(Vocabulary.desktopExpertLogEmpty)
            .font(AgnesTheme.bodyFont)
            .foregroundStyle(AgnesTheme.textMuted)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
          List(filtered, selection: $selection) { entry in
            row(entry).tag(entry.id)
          }
          .frame(minWidth: 320)
        }
        Divider().overlay(AgnesTheme.border)
        detail
          .frame(width: 380)
      }
      Text(Vocabulary.desktopExpertLogRedactionNote)
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
        .padding(AgnesTheme.compactSpacing)
    }
  }

  private var toolbar: some View {
    HStack(spacing: AgnesTheme.compactSpacing) {
      Picker(selection: $outcomeFilter) {
        Text(Vocabulary.desktopExpertLogAllOutcomes).tag(CLILogEntry.Outcome?.none)
        ForEach(CLILogEntry.Outcome.allCases, id: \.self) { outcome in
          Text(ExpertFormatting.outcomeTitle(outcome)).tag(CLILogEntry.Outcome?.some(outcome))
        }
      } label: {
        EmptyView()
      }
      .labelsHidden()
      .frame(width: 160)
      TextField(Vocabulary.desktopExpertLogFilterPlaceholder, text: $commandFilter)
        .textFieldStyle(.roundedBorder)
        .frame(width: 200)
      Spacer()
      TimelineView(.periodic(from: .now, by: 5)) { context in
        let capturing = observer.captureEndsAt.map { context.date < $0 } ?? false
        HStack(spacing: AgnesTheme.compactSpacing) {
          if capturing, let until = observer.captureEndsAt {
            Text(
              Vocabulary.desktopExpertLogCapturingUntil(
                time: until.formatted(date: .omitted, time: .shortened))
            )
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.warnInk)
          }
          Toggle(
            Vocabulary.desktopExpertLogCapture,
            isOn: Binding(get: { capturing }, set: { observer.setCapturing($0) })
          )
          .toggleStyle(.switch)
          .controlSize(.small)
        }
      }
      Button(Vocabulary.desktopExpertLogClear) { observer.clear() }
        .buttonStyle(AgnesSecondaryButtonStyle())
    }
    .padding(AgnesTheme.compactSpacing)
  }

  private func row(_ entry: CLILogEntry) -> some View {
    HStack(spacing: AgnesTheme.compactSpacing) {
      Circle()
        .fill(ExpertFormatting.outcomeColor(entry.outcome))
        .frame(width: 7, height: 7)
      Text(entry.operation)
        .font(AgnesTheme.monoFont(size: 12))
        .foregroundStyle(AgnesTheme.text)
        .lineLimit(1)
      Spacer(minLength: 0)
      if let duration = entry.duration {
        Text(ExpertFormatting.milliseconds(duration))
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
      }
      Text(entry.startedAt.formatted(date: .omitted, time: .standard))
        .font(AgnesTheme.metaFont)
        .foregroundStyle(AgnesTheme.textMuted)
    }
  }

  @ViewBuilder
  private var detail: some View {
    if let selection, let entry = observer.entries.first(where: { $0.id == selection }) {
      ScrollView {
        VStack(alignment: .leading, spacing: 10) {
          HStack {
            Text(ExpertFormatting.outcomeTitle(entry.outcome))
              .font(AgnesTheme.font(size: 13, weight: .semibold))
              .foregroundStyle(ExpertFormatting.outcomeColor(entry.outcome))
            Spacer()
            Button(Vocabulary.desktopExpertLogCopyEntry) {
              let pasteboard = NSPasteboard.general
              pasteboard.clearContents()
              pasteboard.setString(entry.copyText, forType: .string)
            }
            .buttonStyle(AgnesSecondaryButtonStyle())
          }
          field(Vocabulary.desktopExpertFieldArguments, entry.arguments.joined(separator: " "))
          field(
            Vocabulary.desktopExpertFieldStarted,
            entry.startedAt.formatted(date: .abbreviated, time: .standard))
          if let duration = entry.duration {
            field(Vocabulary.desktopExpertFieldDuration, ExpertFormatting.milliseconds(duration))
          }
          if let exit = entry.exitStatus {
            field(Vocabulary.desktopExpertFieldExitStatus, String(exit))
          }
          if let code = entry.errorCode {
            field(Vocabulary.desktopExpertFieldErrorCode, code)
          }
          field(
            Vocabulary.desktopExpertFieldOutput,
            Vocabulary.desktopExpertBytes(count: entry.standardOutputBytes))
          if !entry.standardErrorTail.isEmpty {
            field(Vocabulary.desktopExpertFieldErrorOutput, entry.standardErrorTail)
          }
          if let response = entry.capturedResponse {
            field(Vocabulary.desktopExpertFieldResponse, response)
          }
        }
        .padding(AgnesTheme.spacing)
        .frame(maxWidth: .infinity, alignment: .leading)
      }
    } else {
      Color.clear
    }
  }

  private func field(_ label: String, _ value: String) -> some View {
    VStack(alignment: .leading, spacing: 3) {
      Text(label).agnesSectionLabel()
      Text(value)
        .font(AgnesTheme.monoFont(size: 12))
        .foregroundStyle(AgnesTheme.text)
        .textSelection(.enabled)
        .fixedSize(horizontal: false, vertical: true)
    }
  }
}

struct ExpertEnvironmentView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  let workspace: WorkspaceModels
  @StateObject private var observer = CLILogObserver()
  @State private var check: ConnectionCheck?
  @State private var isChecking = false

  var body: some View {
    TimelineView(.periodic(from: .now, by: 10)) { context in
      ScrollView {
        VStack(alignment: .leading, spacing: AgnesTheme.sectionSpacing) {
          group(nil) {
            row(Vocabulary.desktopExpertEnvAppVersion, ExpertFormatting.appVersion)
            row(Vocabulary.desktopExpertEnvCliPath, app.resolvedExecutablePath)
            row(Vocabulary.desktopExpertEnvCliVersion, app.cliVersion)
            row(Vocabulary.desktopExpertEnvServer, account.statusReport?.apiUrl ?? account.webUrl)
            row(
              Vocabulary.desktopExpertEnvInstance,
              account.statusReport?.instanceId ?? account.identity?.instance.id)
            row(Vocabulary.desktopExpertEnvCredential, account.identity?.credential)
            row(Vocabulary.desktopExpertEnvAccount, account.identity?.email)
            row(Vocabulary.desktopExpertEnvSlots, slots)
            row(
              Vocabulary.desktopExpertEnvPending,
              Vocabulary.desktopExpertEnvPendingValue(count: observer.runningCount))
          }
          group(Vocabulary.desktopExpertEnvLastRefresh) {
            row(Vocabulary.railLibrary, ExpertFormatting.age(of: workspace.library.lastLoadedAt, now: context.date))
            row(Vocabulary.railAgents, ExpertFormatting.age(of: workspace.agents.lastLoadedAt, now: context.date))
            row(Vocabulary.railChats, ExpertFormatting.age(of: workspace.chats.lastLoadedAt, now: context.date))
            row(
              Vocabulary.desktopExpertEnvSuggestions,
              ExpertFormatting.age(of: workspace.dashboard.lastLoadedAt, now: context.date))
          }
          group(Vocabulary.desktopExpertEnvCapabilities) {
            ForEach(Capability.allCases, id: \.self) { capability in
              row(
                capability.rawValue,
                ExpertFormatting.capabilityTitle(
                  account.identity?.features.state(capability) ?? .unknown),
                monospacedLabel: true)
            }
          }
          connectionCheck
        }
        .padding(AgnesTheme.sectionSpacing)
        .frame(maxWidth: 760, alignment: .leading)
      }
    }
  }

  private var slots: String? {
    guard let slots = account.identity?.conversations else { return nil }
    guard let limit = slots.limit else { return String(slots.running) }
    return Vocabulary.desktopExpertEnvSlotsValue(running: slots.running, limit: limit)
  }

  private var connectionCheck: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
      Button(isChecking ? Vocabulary.desktopExpertChecking : Vocabulary.desktopExpertCheckConnection) {
        guard let executable = app.executableURL else { return }
        isChecking = true
        Task {
          check = await account.checkConnection(executable: executable)
          isChecking = false
        }
      }
      .buttonStyle(AgnesPrimaryButtonStyle())
      .disabled(isChecking || app.executableURL == nil)
      if let check {
        row(Self.statusCommand, describe(check.status, check.statusDuration), monospacedLabel: true)
        row(Self.whoamiCommand, describe(check.whoami, check.whoamiDuration), monospacedLabel: true)
      }
    }
  }

  private static let statusCommand = "agnes status --json"
  private static let whoamiCommand = "agnes whoami --json"

  private func describe(_ result: Result<Void, ConnectionCheckFailure>, _ duration: Duration) -> String {
    let ms = ExpertFormatting.milliseconds(duration)
    switch result {
    case .success: return Vocabulary.desktopExpertCheckOk(ms: ms)
    case .failure(let failure):
      return Vocabulary.desktopExpertCheckFailed(
        ms: ms, message: CLIRedaction.redact(text: failure.message))
    }
  }

  private func group<Content: View>(_ title: String?, @ViewBuilder content: () -> Content)
    -> some View
  {
    VStack(alignment: .leading, spacing: 6) {
      if let title { Text(title).agnesSectionLabel() }
      VStack(alignment: .leading, spacing: 6) { content() }
        .agnesCard(padding: 14)
    }
  }

  private func row(_ label: String, _ value: String?, monospacedLabel: Bool = false) -> some View {
    HStack(alignment: .firstTextBaseline, spacing: AgnesTheme.spacing) {
      Text(label)
        .font(monospacedLabel ? AgnesTheme.monoFont(size: 12) : AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textSecondary)
        .frame(width: 220, alignment: .leading)
      Text(value ?? Vocabulary.desktopExpertEnvUnknown)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.text)
        .textSelection(.enabled)
      Spacer(minLength: 0)
    }
  }
}

struct ExpertChatProtocolView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var chat: ChatModel
  @Environment(\.openWindow) private var openWindow

  var body: some View {
    HStack(alignment: .top, spacing: 0) {
      VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
        Toggle(
          Vocabulary.desktopDeveloperShowChatInspector,
          isOn: Binding(
            get: { app.isChatInspectorVisible },
            set: { app.isChatInspectorVisible = $0 })
        )
        .toggleStyle(.switch)
        if chat.selectedConversationID == nil {
          Text(Vocabulary.desktopExpertNoConversation)
            .font(AgnesTheme.bodyFont)
            .foregroundStyle(AgnesTheme.textMuted)
        } else {
          ChatInspectorView(model: chat)
            .frame(maxHeight: .infinity)
        }
      }
      .padding(AgnesTheme.spacing)
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
      Divider().overlay(AgnesTheme.border)
      VStack(alignment: .leading, spacing: AgnesTheme.compactSpacing) {
        Text(Vocabulary.desktopOneShotRun)
          .font(AgnesTheme.font(size: 15, weight: .semibold))
          .foregroundStyle(AgnesTheme.text)
        Label {
          Text(Vocabulary.desktopExpertOneShotWarning)
            .fixedSize(horizontal: false, vertical: true)
        } icon: {
          Image(systemName: "exclamationmark.triangle.fill").foregroundStyle(AgnesTheme.warnIcon)
        }
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.warnInk)
        .padding(10)
        .background(AgnesTheme.warnBackground, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
        Text(Vocabulary.desktopOneShotRunLede)
          .font(AgnesTheme.metaFont)
          .foregroundStyle(AgnesTheme.textMuted)
          .fixedSize(horizontal: false, vertical: true)
        Button(Vocabulary.desktopOneShotRunMenuItem) {
          openWindow(id: AgnesWindowMetrics.oneShotWindowID)
        }
        .buttonStyle(AgnesSecondaryButtonStyle())
        Spacer()
      }
      .padding(AgnesTheme.spacing)
      .frame(width: 320)
    }
  }
}

struct ExpertDiagnosticsView: View {
  @ObservedObject var app: AppModel
  @ObservedObject var account: AccountModel
  @StateObject private var observer = CLILogObserver()
  @State private var copied = false

  private var report: String {
    ExpertDiagnostics.report(
      ExpertDiagnosticsInput(
        generatedAt: Date(), appVersion: ExpertFormatting.appVersion, cliVersion: app.cliVersion,
        accountID: account.identity?.accountId, instanceID: account.identity?.instance.id,
        email: account.identity?.email, credential: account.identity?.credential,
        features: account.identity?.features, entries: observer.entries))
  }

  var body: some View {
    VStack(alignment: .leading, spacing: AgnesTheme.spacing) {
      Text(Vocabulary.desktopExpertDiagnosticsLede)
        .font(AgnesTheme.bodyFont)
        .foregroundStyle(AgnesTheme.textSecondary)
        .fixedSize(horizontal: false, vertical: true)
      HStack(spacing: AgnesTheme.compactSpacing) {
        Button(Vocabulary.desktopExpertCopyDiagnostics) {
          let pasteboard = NSPasteboard.general
          pasteboard.clearContents()
          pasteboard.setString(report, forType: .string)
          copied = true
        }
        .buttonStyle(AgnesPrimaryButtonStyle())
        if copied {
          Text(Vocabulary.desktopExpertCopied)
            .font(AgnesTheme.metaFont)
            .foregroundStyle(AgnesTheme.successInk)
        }
      }
      ScrollView {
        Text(report)
          .font(AgnesTheme.monoFont(size: 12))
          .foregroundStyle(AgnesTheme.text)
          .textSelection(.enabled)
          .frame(maxWidth: .infinity, alignment: .leading)
          .padding(AgnesTheme.spacing)
      }
      .background(AgnesTheme.surface, in: RoundedRectangle(cornerRadius: AgnesTheme.cardRadius))
      .overlay {
        RoundedRectangle(cornerRadius: AgnesTheme.cardRadius).stroke(AgnesTheme.border)
      }
    }
    .padding(AgnesTheme.sectionSpacing)
  }
}

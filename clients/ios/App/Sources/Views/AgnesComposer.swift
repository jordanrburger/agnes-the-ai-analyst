import AgnesCore
import Observation
import SwiftUI

struct ComposerAccessory {
  let content: @MainActor (Binding<String>) -> AnyView
}

private struct ComposerAccessoryKey: EnvironmentKey {
  static let defaultValue: ComposerAccessory? = nil
}

extension EnvironmentValues {
  var composerAccessory: ComposerAccessory? {
    get { self[ComposerAccessoryKey.self] }
    set { self[ComposerAccessoryKey.self] = newValue }
  }
}

struct AgnesContext: Equatable {
  let title: String
  let link: URL

  var line: String { "\(title)\n\(link.absoluteString)" }

  static func savedLink(readerURL: String, shareID: String) -> URL? {
    guard let origin = ReaderOrigin.home(readerURL, shareID: shareID),
      var components = URLComponents(url: origin, resolvingAgainstBaseURL: false)
    else { return nil }
    components.percentEncodedPath = "/p/\(AgnesAPI.segment(shareID))"
    return components.url
  }
}

protocol AskBackend: Sendable {
  func agents() async throws -> [AgentSummary]
  func createTopic(agentSlug: String, title: String) async throws -> AgentThreadRow
  func threads(agentSlug: String, pageSize: Int, maxPages: Int) async throws -> [AgentThreadRow]
}

extension AgnesAPI: AskBackend {}

enum AskOutcome: Equatable {
  case opened(AgentRoute)
  case notice(String)
  case unauthorized
  case dropped
}

struct UncertainTopic: Equatable {
  let agentSlug: String
  let agentName: String
  let title: String
  let at: Date

  func reusable(_ row: AgentThreadRow) -> Bool {
    !row.isMain && !row.isClosed && row.title == title && (row.messageCount ?? 0) == 0 && row.lastMessageAt == nil
  }
}

@MainActor
@Observable
final class AgnesComposerModel {
  static let titleLength = 60
  static let lookupPage = 50

  var text = ""
  var attached: AgnesContext?
  private(set) var sending = false
  private(set) var notice: String?
  private(set) var uncertain: UncertainTopic?

  init(attached: AgnesContext?) {
    self.attached = attached
  }

  var canSend: Bool {
    !sending && !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
  }

  var message: String {
    let body = text.trimmingCharacters(in: .whitespacesAndNewlines)
    return attached.map { body + "\n\n" + $0.line } ?? body
  }

  static func title(_ text: String) -> String {
    let first = text.split(whereSeparator: \.isNewline).first.map(String.init) ?? text
    let trimmed = first.trimmingCharacters(in: .whitespacesAndNewlines)
    guard trimmed.count > titleLength else { return trimmed }
    return String(trimmed.prefix(titleLength - 1)).trimmingCharacters(in: .whitespaces) + "…"
  }

  static func uncertain(_ error: APIError) -> Bool {
    switch error {
    case .transport, .invalidResponse: return true
    case .server(let status, _, _): return status >= 500
    default: return false
    }
  }

  func start(backend: any AskBackend, stillCurrent: () -> Bool, now: Date = Date()) async -> AskOutcome {
    guard canSend else { return .dropped }
    sending = true
    notice = nil
    defer { sending = false }
    do {
      if let pending = uncertain {
        let rows: [AgentThreadRow]
        do {
          rows = try await backend.threads(agentSlug: pending.agentSlug, pageSize: Self.lookupPage, maxPages: 1)
        } catch APIError.unauthorized {
          return .unauthorized
        } catch {
          return say(PhoneText.agnesCheckTeam)
        }
        guard stillCurrent() else { return .dropped }
        if let found = rows.first(where: pending.reusable) {
          uncertain = nil
          return .opened(AgentRoute(slug: pending.agentSlug, name: pending.agentName, threadID: found.sessionID))
        }
        uncertain = nil
        return try await create(backend, slug: pending.agentSlug, name: pending.agentName, stillCurrent, now)
      }
      let agents = try await backend.agents()
      guard stillCurrent() else { return .dropped }
      guard let agent = agents.first(where: \.isDefault) else { return say(PhoneText.agnesNoDefaultAgent) }
      return try await create(backend, slug: agent.slug, name: agent.name, stillCurrent, now)
    } catch APIError.unauthorized {
      return .unauthorized
    } catch APIError.topicsDisabled, APIError.conversationsDisabled, APIError.agentsDisabled {
      return say(PhoneText.agnesUnavailable)
    } catch let apiError as APIError {
      return say(apiError.userMessage)
    } catch {
      return say(APIError.transport(error.localizedDescription).userMessage)
    }
  }

  private func create(
    _ backend: any AskBackend, slug: String, name: String, _ stillCurrent: () -> Bool, _ now: Date
  ) async throws -> AskOutcome {
    let title = Self.title(text)
    let topic: AgentThreadRow
    do {
      topic = try await backend.createTopic(agentSlug: slug, title: title)
    } catch let apiError as APIError where Self.uncertain(apiError) {
      uncertain = UncertainTopic(agentSlug: slug, agentName: name, title: title, at: now)
      return say(PhoneText.agnesUncertain)
    }
    guard stillCurrent() else { return .dropped }
    return .opened(AgentRoute(slug: slug, name: name, threadID: topic.sessionID))
  }

  private func say(_ text: String) -> AskOutcome {
    notice = text
    return .notice(text)
  }

  func send(app: AppModel) async -> Bool {
    guard let account = app.selectedAccount, let api = app.api else { return false }
    let message = message
    let outcome = await start(backend: api, stillCurrent: { app.selectedAccount == account })
    switch outcome {
    case .opened(let route):
      app.open(route, firstMessage: message)
      text = ""
      return true
    case .unauthorized:
      app.expire(rejecting: api)
      return false
    case .notice, .dropped:
      return false
    }
  }
}

struct AgnesComposerSheet: View {
  @Environment(AppModel.self) private var app
  @Environment(\.dismiss) private var dismiss
  @Environment(\.composerAccessory) private var accessory
  @State private var model: AgnesComposerModel
  @FocusState private var focused: Bool

  init(context: AgnesContext?) {
    _model = State(initialValue: AgnesComposerModel(attached: context))
  }

  var body: some View {
    @Bindable var model = model
    NavigationStack {
      VStack(alignment: .leading, spacing: 12) {
        if let attached = model.attached {
          HStack(spacing: 8) {
            Image(systemName: "doc.text")
              .foregroundStyle(Paper.action)
              .accessibilityHidden(true)
            Text(attached.title)
              .font(.subheadline)
              .foregroundStyle(Paper.text)
              .lineLimit(1)
            Spacer(minLength: 4)
            Button {
              model.attached = nil
            } label: {
              Image(systemName: "xmark.circle.fill")
                .foregroundStyle(Paper.textMuted)
            }
            .accessibilityLabel(PhoneText.agnesRemoveArtifact)
          }
          .padding(10)
          .background(RoundedRectangle(cornerRadius: 10).fill(Paper.actionTint))
          .accessibilityElement(children: .combine)
          .accessibilityLabel(PhoneText.agnesAbout(attached.title))
        }
        HStack(alignment: .bottom, spacing: 8) {
          TextField(PhoneText.agnesComposerPrompt, text: $model.text, axis: .vertical)
            .lineLimit(3...8)
            .focused($focused)
            .disabled(model.sending)
            .padding(12)
            .background(RoundedRectangle(cornerRadius: 12).fill(Paper.surface))
          if let accessory { accessory.content($model.text) }
        }
        if let notice = model.notice {
          Text(notice)
            .font(.callout)
            .foregroundStyle(Paper.textSecondary)
            .accessibilityAddTraits(.updatesFrequently)
        }
        Spacer(minLength: 0)
      }
      .padding(16)
      .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
      .background(Paper.canvas.ignoresSafeArea())
      .navigationTitle(PhoneText.askAgnes)
      .navigationBarTitleDisplayMode(.inline)
      .toolbar {
        ToolbarItem(placement: .cancellationAction) {
          Button(PhoneText.cancel) { dismiss() }
        }
        ToolbarItem(placement: .confirmationAction) {
          if model.sending {
            ProgressView()
          } else {
            Button(PhoneText.send) {
              Task { if await model.send(app: app) { dismiss() } }
            }
            .disabled(!model.canSend)
          }
        }
      }
    }
    .tint(Paper.action)
    .presentationDetents([.medium, .large])
    .interactiveDismissDisabled(model.sending)
    .onAppear { focused = true }
  }
}

struct AgnesButton: View {
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      Image(systemName: "sparkles")
        .font(.title2.weight(.semibold))
        .foregroundStyle(Paper.actionInk)
        .frame(width: 56, height: 56)
        .background(Circle().fill(Paper.actionFill))
        .shadow(color: .black.opacity(0.18), radius: 6, y: 2)
    }
    .accessibilityLabel(PhoneText.askAgnes)
    .accessibilityHint(PhoneText.askAgnesHint)
  }
}

private struct FloatingAgnes: ViewModifier {
  var onComposing: ((Bool) -> Void)?
  @State private var composing = false

  func body(content: Content) -> some View {
    content
      .safeAreaInset(edge: .bottom, alignment: .trailing, spacing: 0) {
        AgnesButton { composing = true }
          .padding(.trailing, 16)
          .padding(.bottom, 12)
      }
      .sheet(isPresented: $composing) {
        AgnesComposerSheet(context: nil)
      }
      .onChange(of: composing) { _, shown in onComposing?(shown) }
  }
}

struct AskAgnesToolbarButton: View {
  let about: Bool
  let action: () -> Void

  var body: some View {
    Button(action: action) {
      Image(systemName: "sparkles")
    }
    .accessibilityLabel(PhoneText.askAgnes)
    .accessibilityHint(about ? PhoneText.askAgnesAboutHint : PhoneText.askAgnesHint)
  }
}

extension View {
  func floatingAgnes(onComposing: ((Bool) -> Void)? = nil) -> some View {
    modifier(FloatingAgnes(onComposing: onComposing))
  }
}

struct SheetDoneToolbar: ToolbarContent {
  @Environment(\.dismiss) private var dismiss

  var body: some ToolbarContent {
    ToolbarItem(placement: .cancellationAction) {
      Button(PhoneText.done) { dismiss() }
    }
  }
}

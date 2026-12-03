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
}

@MainActor
@Observable
final class AgnesComposerModel {
  static let titleLength = 60

  var text = ""
  var attached: AgnesContext?
  private(set) var sending = false
  private(set) var notice: String?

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

  func send(app: AppModel) async -> Bool {
    guard canSend, let account = app.selectedAccount, let api = app.api else { return false }
    let message = message
    let title = Self.title(text)
    sending = true
    notice = nil
    defer { sending = false }
    do {
      let agents = try await api.agents()
      guard app.selectedAccount == account else { return false }
      guard let agent = agents.first(where: \.isDefault) else {
        notice = PhoneText.agnesNoDefaultAgent
        return false
      }
      let topic = try await api.createTopic(agentSlug: agent.slug, title: title)
      guard app.selectedAccount == account else { return false }
      app.open(AgentRoute(slug: agent.slug, name: agent.name, threadID: topic.sessionID), firstMessage: message)
      text = ""
      return true
    } catch APIError.unauthorized {
      app.expire(rejecting: api)
    } catch APIError.topicsDisabled, APIError.conversationsDisabled, APIError.agentsDisabled {
      notice = PhoneText.agnesUnavailable
    } catch let apiError as APIError {
      notice = apiError.userMessage
    } catch {
      notice = APIError.transport(error.localizedDescription).userMessage
    }
    return false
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
  func floatingAgnes() -> some View {
    modifier(FloatingAgnes())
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

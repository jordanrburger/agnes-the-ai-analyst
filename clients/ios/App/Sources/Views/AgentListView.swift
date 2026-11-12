import AgnesCore
import Observation
import SwiftUI

struct AgentRow: Identifiable, Equatable {
  let agent: AgentSummary
  var conversation: AgentConversationRow?

  var id: String { agent.id }
  var isPersonal: Bool { conversation?.isPersonalAgent ?? false }
  var hasUnread: Bool { conversation?.hasUnread ?? false }

  static func merge(agents: [AgentSummary], conversations: [AgentConversationRow]) -> [AgentRow] {
    let byAgent = Dictionary(conversations.map { ($0.agentID, $0) }, uniquingKeysWith: { first, _ in first })
    let rows = agents.map { AgentRow(agent: $0, conversation: byAgent[$0.id]) }
    return rows.sorted { left, right in
      if left.isPersonal != right.isPersonal { return left.isPersonal }
      if left.agent.isDefault != right.agent.isDefault { return left.agent.isDefault }
      return left.agent.name.localizedCaseInsensitiveCompare(right.agent.name) == .orderedAscending
    }
  }
}

@MainActor
@Observable
final class AgentListModel {
  private(set) var rows: [AgentRow] = []
  private(set) var loading = false
  private(set) var error: String?

  func load(api: AgnesAPI, onUnauthorized: () -> Void) async {
    loading = true
    defer { loading = false }
    do {
      async let agents = api.agents()
      async let conversations = api.agentConversations()
      rows = AgentRow.merge(agents: try await agents, conversations: try await conversations)
      error = nil
    } catch APIError.unauthorized {
      onUnauthorized()
    } catch let apiError as APIError {
      error = apiError.userMessage
    } catch {
      self.error = APIError.transport(error.localizedDescription).userMessage
    }
  }

  func markRead(sessionID: String, seq: Int) {
    rows = rows.map { row in
      var copy = row
      copy.conversation = row.conversation?.markingRead(sessionID: sessionID, upTo: seq)
      return copy
    }
  }
}

struct AgentListView: View {
  @Environment(AppModel.self) private var app
  let session: AuthSession
  @State private var model = AgentListModel()
  @State private var confirmingSignOut = false
  @State private var signingOut = false

  var body: some View {
    @Bindable var app = app
    NavigationStack(path: $app.path) {
      List {
        if let error = model.error {
          Section {
            Text(error)
              .foregroundStyle(Paper.dangerInk)
              .font(.callout)
          }
        }
        if model.rows.isEmpty, !model.loading, model.error == nil {
          Text(PhoneText.agentsEmpty)
            .foregroundStyle(Paper.textMuted)
        }
        ForEach(model.rows) { row in
          NavigationLink(value: AgentRoute(slug: row.agent.slug, name: row.agent.name, threadID: nil)) {
            AgentRowView(row: row)
          }
          .listRowBackground(Paper.surface)
        }
      }
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .overlay {
        if model.loading, model.rows.isEmpty { ProgressView() }
      }
      .navigationTitle(PhoneText.agentsTitle)
      .refreshable { await reload() }
      .task { await reload() }
      .toolbar {
        ToolbarItem(placement: .topBarTrailing) {
          Menu {
            Section(session.email) {
              Text(session.displayHost)
            }
            if app.push.canEnable {
              Button(PhoneText.enableNotifications) {
                Task { await app.push.enableNotifications() }
              }
            }
            Button(PhoneText.signOut, role: .destructive) { confirmingSignOut = true }
          } label: {
            Image(systemName: "person.crop.circle")
              .accessibilityLabel(PhoneText.account)
          }
          .disabled(signingOut)
        }
      }
      .confirmationDialog(PhoneText.signOutConfirm, isPresented: $confirmingSignOut, titleVisibility: .visible) {
        Button(PhoneText.signOut, role: .destructive) {
          signingOut = true
          Task {
            await app.signOut()
            signingOut = false
          }
        }
        Button(PhoneText.cancel, role: .cancel) {}
      }
      .navigationDestination(for: AgentRoute.self) { route in
        if let api = app.api {
          ConversationScreen(route: route, api: api) { sessionID, seq in
            model.markRead(sessionID: sessionID, seq: seq)
          }
        }
      }
    }
    .overlay(alignment: .top) {
      if let notice = app.notice {
        Text(notice)
          .font(.callout)
          .foregroundStyle(Paper.infoInk)
          .padding(12)
          .frame(maxWidth: .infinity, alignment: .leading)
          .background(RoundedRectangle(cornerRadius: 10).fill(Paper.infoBackground))
          .padding(.horizontal, 16)
          .padding(.top, 8)
          .onTapGesture { app.dismissNotice() }
          .accessibilityAddTraits(.updatesFrequently)
          .transition(.move(edge: .top).combined(with: .opacity))
      }
    }
    .animation(.easeOut(duration: 0.2), value: app.notice)
    .tint(Paper.action)
    .sheet(isPresented: .constant(app.push.explainerVisible)) {
      PushExplainerView()
        .interactiveDismissDisabled()
    }
    .onChange(of: app.path) { _, path in
      if path.isEmpty { Task { await reload() } }
    }
  }

  private func reload() async {
    guard let api = app.api else { return }
    await model.load(api: api, onUnauthorized: app.expire)
  }
}

struct AgentRowView: View {
  let row: AgentRow

  var body: some View {
    HStack(spacing: 12) {
      Text(row.agent.initials)
        .font(.subheadline.weight(.semibold))
        .foregroundStyle(Paper.agentTileInk)
        .frame(width: 40, height: 40)
        .background(Circle().fill(Paper.agentTileBackground))
        .accessibilityHidden(true)
      VStack(alignment: .leading, spacing: 2) {
        Text(row.agent.name)
          .font(.headline)
          .foregroundStyle(Paper.text)
        if let role = row.agent.role {
          Text(role)
            .font(.subheadline)
            .foregroundStyle(Paper.textSecondary)
            .lineLimit(2)
        }
      }
      Spacer(minLength: 8)
      if row.hasUnread {
        Circle()
          .fill(Paper.action)
          .frame(width: 10, height: 10)
          .accessibilityHidden(true)
      }
    }
    .padding(.vertical, 4)
    .accessibilityElement(children: .combine)
    .accessibilityValue(row.hasUnread ? PhoneText.unread : "")
  }
}

struct PushExplainerView: View {
  @Environment(AppModel.self) private var app

  var body: some View {
    VStack(alignment: .leading, spacing: 20) {
      Image(systemName: "bell.badge")
        .font(.largeTitle)
        .foregroundStyle(Paper.action)
        .accessibilityHidden(true)
      Text(PhoneText.pushExplainerTitle)
        .font(.title2.weight(.semibold))
        .foregroundStyle(Paper.text)
        .accessibilityAddTraits(.isHeader)
      Text(PhoneText.pushExplainerBody)
        .font(.body)
        .foregroundStyle(Paper.textSecondary)
      Spacer(minLength: 0)
      Button {
        Task { await app.push.answerExplainer(allow: true) }
      } label: {
        Text(PhoneText.pushExplainerAllow)
          .font(.headline)
          .frame(maxWidth: .infinity)
          .padding(.vertical, 6)
      }
      .buttonStyle(.borderedProminent)
      .tint(Paper.actionFill)
      .foregroundStyle(Paper.actionInk)
      Button(PhoneText.pushExplainerLater) {
        Task { await app.push.answerExplainer(allow: false) }
      }
      .frame(maxWidth: .infinity)
      .foregroundStyle(Paper.textSecondary)
    }
    .padding(24)
    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    .background(Paper.canvas.ignoresSafeArea())
    .presentationDetents([.medium])
  }
}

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

protocol AgentListBackend: Sendable {
  func agents() async throws -> [AgentSummary]
  func agentConversations() async throws -> [AgentConversationRow]
}

@MainActor
@Observable
final class AgentListModel {
  private(set) var rows: [AgentRow] = []
  private(set) var loading = false
  private(set) var error: String?

  private var generation = 0
  private var readSeqs: [String: Int] = [:]

  func load(api: any AgentListBackend, onUnauthorized: () -> Void) async {
    generation += 1
    let current = generation
    loading = true
    defer { if current == generation { loading = false } }
    do {
      async let agents = api.agents()
      async let conversations = api.agentConversations()
      let fresh = AgentRow.merge(agents: try await agents, conversations: try await conversations)
      guard current == generation else { return }
      rows = fresh
      for (sessionID, seq) in readSeqs { applyRead(sessionID: sessionID, seq: seq) }
      error = nil
    } catch APIError.unauthorized {
      guard current == generation else { return }
      onUnauthorized()
    } catch let apiError as APIError {
      guard current == generation, !Task.isCancelled else { return }
      error = apiError.userMessage
    } catch {
      guard current == generation, !Task.isCancelled else { return }
      self.error = APIError.transport(error.localizedDescription).userMessage
    }
  }

  func markRead(sessionID: String, seq: Int) {
    readSeqs[sessionID] = max(seq, readSeqs[sessionID] ?? 0)
    applyRead(sessionID: sessionID, seq: seq)
  }

  private func applyRead(sessionID: String, seq: Int) {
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
  @Environment(\.horizontalSizeClass) private var sizeClass

  var body: some View {
    @Bindable var app = app
    ListDetailView(
      path: $app.path, firstRow: model.rows.first?.id, emptyText: PhoneText.pickAgent,
      emptySymbol: "bubble.left.and.bubble.right"
    ) {
      List {
        if let error = model.error, ServerText.isCalm(error) {
          if model.rows.isEmpty {
            LoadFailure(message: error) { Task { await reload() } }.listRowBackground(Color.clear)
          }
        } else if let error = model.error {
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
          ListDetailRow(
            route: .agent(AgentRoute(slug: row.agent.slug, name: row.agent.name)),
            selected: app.path.first?.agentSlug == row.agent.slug
          ) {
            open(row)
          } label: {
            AgentRowView(row: row).keepsListPlace(row.id)
          }
        }
      }
      .listStyle(.insetGrouped)
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .overlay {
        if model.loading, model.rows.isEmpty { ProgressView() }
      }
      .navigationTitle(PhoneText.teamTitle)
      .serverBanner(shown: !model.rows.isEmpty)
      .refreshable { await reload() }
      .onServerReturn(visible: app.tab == .team) { Task { await reload() } }
      .task { await reload() }
      .toolbar {
        AccountToolbar(session: session, confirmingSignOut: $confirmingSignOut, signingOut: signingOut)
      }
      .floatingAgnes()
    } detail: { route in
      if let api = app.api {
        switch route {
        case .agent(let agent):
          ConversationScreen(route: agent, api: api) { sessionID, seq in
            model.markRead(sessionID: sessionID, seq: seq)
          }
        case .artifact(let artifact), .space(let artifact):
          ArtifactScreen(route: artifact, api: api)
        case .recent, .spaces:
          EmptyView()
        }
      }
    }
    .environment(\.pushArtifact) { route in app.path.append(.artifact(route)) }
    .tint(Paper.action)
    .signOutConfirmation(isPresented: $confirmingSignOut, signingOut: $signingOut)
    .onChange(of: app.path.first) { _, first in
      if first == nil || sizeClass == .regular { Task { await reload() } }
    }
  }

  private func open(_ row: AgentRow) {
    if case .agent(let shown) = app.path.first, shown.slug == row.agent.slug {
      app.path = Array(app.path.prefix(1))
    } else {
      app.path = [.agent(AgentRoute(slug: row.agent.slug, name: row.agent.name))]
    }
  }

  private func reload() async {
    guard let api = app.api else { return }
    await model.load(api: api, onUnauthorized: { app.expire(rejecting: api) })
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

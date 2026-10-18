import Foundation

@MainActor
final class WorkspaceModels: ObservableObject {
  let library: LibraryBrowseModel
  let agents: AgentsBrowseModel
  let chats: ChatsBrowseModel
  let dashboard: ChatDashboardModel
  let agentConversations: AgentConversationsModel
  let inbox: InboxModel
  let artifacts: ArtifactsModel

  init(
    library: LibraryBrowseModel = LibraryBrowseModel(),
    agents: AgentsBrowseModel = AgentsBrowseModel(),
    chats: ChatsBrowseModel = ChatsBrowseModel(),
    dashboard: ChatDashboardModel = ChatDashboardModel(),
    agentConversations: AgentConversationsModel = AgentConversationsModel(),
    inbox: InboxModel = InboxModel(),
    artifacts: ArtifactsModel = ArtifactsModel()
  ) {
    self.library = library
    self.agents = agents
    self.chats = chats
    self.dashboard = dashboard
    self.agentConversations = agentConversations
    self.inbox = inbox
    self.artifacts = artifacts
  }
}

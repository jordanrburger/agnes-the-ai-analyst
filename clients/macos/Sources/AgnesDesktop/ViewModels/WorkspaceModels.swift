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
  let channels: ChannelsModel
  let channel: ChannelModel

  init(
    library: LibraryBrowseModel = LibraryBrowseModel(),
    agents: AgentsBrowseModel = AgentsBrowseModel(),
    chats: ChatsBrowseModel = ChatsBrowseModel(),
    dashboard: ChatDashboardModel = ChatDashboardModel(),
    agentConversations: AgentConversationsModel = AgentConversationsModel(),
    inbox: InboxModel = InboxModel(),
    artifacts: ArtifactsModel = ArtifactsModel(),
    channels: ChannelsModel = ChannelsModel(),
    channel: ChannelModel = ChannelModel()
  ) {
    self.library = library
    self.agents = agents
    self.chats = chats
    self.dashboard = dashboard
    self.agentConversations = agentConversations
    self.inbox = inbox
    self.artifacts = artifacts
    self.channels = channels
    self.channel = channel
  }
}

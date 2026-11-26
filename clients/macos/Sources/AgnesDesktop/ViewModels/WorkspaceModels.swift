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
  let artifactsHome: ArtifactsHomeModel
  let reader: ArtifactReaderModel
  let readerComments: ReaderCommentsModel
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
    artifactsHome: ArtifactsHomeModel = ArtifactsHomeModel(),
    reader: ArtifactReaderModel = ArtifactReaderModel(),
    readerComments: ReaderCommentsModel = ReaderCommentsModel(),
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
    self.artifactsHome = artifactsHome
    self.reader = reader
    self.readerComments = readerComments
    self.channels = channels
    self.channel = channel
  }
}

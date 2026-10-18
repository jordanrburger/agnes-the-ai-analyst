import Foundation

@MainActor
final class WorkspaceModels: ObservableObject {
  let library: LibraryBrowseModel
  let agents: AgentsBrowseModel
  let chats: ChatsBrowseModel
  let dashboard: ChatDashboardModel

  init(
    library: LibraryBrowseModel = LibraryBrowseModel(),
    agents: AgentsBrowseModel = AgentsBrowseModel(),
    chats: ChatsBrowseModel = ChatsBrowseModel(),
    dashboard: ChatDashboardModel = ChatDashboardModel()
  ) {
    self.library = library
    self.agents = agents
    self.chats = chats
    self.dashboard = dashboard
  }
}

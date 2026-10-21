import AgnesCore
import Foundation

enum RailTarget: Equatable {
  case newChat
  case native(AppModel.Destination)
  case browser(path: String)
}

struct RailItem: Identifiable, Equatable {
  let id: String
  let title: String
  let systemImage: String
  let target: RailTarget
  var hint: String? = nil

  var opensInBrowser: Bool {
    if case .browser = target { return true }
    return false
  }
}

enum RailSection: String, Identifiable, Equatable {
  case agents
  case channels
  case chats

  var id: String { rawValue }
}

enum RailSectionPhase: Equatable {
  case loading
  case rows
  case failed
  case hidden

  static func resolve(hasRows: Bool, hasLoaded: Bool, failed: Bool, unavailable: Bool)
    -> RailSectionPhase
  {
    if unavailable { return .hidden }
    if hasRows { return .rows }
    if failed { return .failed }
    return hasLoaded ? .hidden : .loading
  }
}

struct AccountMenuItem: Identifiable, Equatable {
  let id: String
  let title: String
  let path: String
}

enum RailLayout {
  static var artifactsSymbol: String {
    if #available(macOS 15, *) { return "text.document" }
    return "doc.text"
  }

  static func browserLinkVisible(_ capability: Capability, for identity: AccountIdentity?) -> Bool {
    guard let identity else { return false }
    return identity.features.state(capability) != .off
  }

  static func primary(
    for identity: AccountIdentity?, inboxAvailability: CLIFeatureAvailability = .unknown,
    artifacts: CLIFeatureAvailability = .unknown
  ) -> [RailItem] {
    var items: [RailItem] = []
    if AppModel.Destination.chat.isVisible(for: identity) {
      items.append(
        RailItem(
          id: "new-chat", title: Vocabulary.railNewChat, systemImage: "plus", target: .newChat))
    }
    if let inbox = inboxItem(for: identity, availability: inboxAvailability) {
      items.append(inbox)
    }
    if let artifactsItem = artifactsItem(for: identity, cli: artifacts) {
      items.append(artifactsItem)
    }
    if let agents = agentsItem(for: identity) {
      items.append(agents)
    }
    items.append(
      RailItem(
        id: "library", title: Vocabulary.railLibrary, systemImage: "books.vertical",
        target: .native(.library)))
    if browserLinkVisible(.dataApps, for: identity) {
      items.append(
        RailItem(
          id: "apps", title: Vocabulary.railApps, systemImage: "square.grid.2x2",
          target: .browser(path: Vocabulary.Path.apps)))
    }
    if browserLinkVisible(.canWallet, for: identity) {
      items.append(
        RailItem(
          id: "wallet", title: Vocabulary.railWallet, systemImage: "wallet.bifold",
          target: .browser(path: Vocabulary.Path.wallet)))
    }
    return items
  }

  static let inboxItemID = "inbox"

  private static func inboxItem(
    for identity: AccountIdentity?, availability: CLIFeatureAvailability
  ) -> RailItem? {
    guard let identity else { return nil }
    switch identity.features.state(.canNotifications) {
    case .on where availability == .needsUpdate:
      return RailItem(
        id: inboxItemID, title: Vocabulary.railInbox, systemImage: "bell",
        target: .browser(path: Vocabulary.Path.inbox), hint: Vocabulary.railInboxCliUpdateHint)
    case .on:
      return RailItem(
        id: inboxItemID, title: Vocabulary.railInbox, systemImage: "bell", target: .native(.inbox))
    case .unknown:
      return RailItem(
        id: inboxItemID, title: Vocabulary.railInbox, systemImage: "bell",
        target: .browser(path: Vocabulary.Path.inbox))
    case .off:
      return nil
    }
  }

  static let artifactsItemID = "artifacts"

  private static func artifactsItem(
    for identity: AccountIdentity?, cli: CLIFeatureAvailability
  ) -> RailItem? {
    guard let identity else { return nil }
    switch identity.features.state(.canArtifacts) {
    case .on where cli == .available:
      return RailItem(
        id: artifactsItemID, title: Vocabulary.railArtifacts, systemImage: artifactsSymbol,
        target: .native(.artifacts))
    case .on, .unknown:
      return RailItem(
        id: artifactsItemID, title: Vocabulary.railArtifacts, systemImage: artifactsSymbol,
        target: .browser(path: Vocabulary.Path.artifacts))
    case .off:
      return nil
    }
  }

  private static func agentsItem(for identity: AccountIdentity?) -> RailItem? {
    guard let identity else { return nil }
    switch identity.features.state(.canAgentProfiles) {
    case .on:
      return RailItem(
        id: "agents", title: Vocabulary.railAgents, systemImage: "cpu",
        target: .native(.agents))
    case .unknown:
      return RailItem(
        id: "agents", title: Vocabulary.railAgents, systemImage: "cpu",
        target: .browser(path: Vocabulary.Path.agents))
    case .off:
      return nil
    }
  }

  static func sections(for identity: AccountIdentity?, accountPending: Bool = false)
    -> [RailSection]
  {
    guard AppModel.Destination.chats.isVisible(for: identity) else { return [] }
    guard let identity else { return accountPending ? [.agents, .channels, .chats] : [.chats] }
    var sections: [RailSection] = []
    if identity.features.state(.canAgentConversations) != .off { sections.append(.agents) }
    if identity.features.state(.canChatChannels) != .off { sections.append(.channels) }
    sections.append(.chats)
    return sections
  }

  static func accountMenu(for identity: AccountIdentity?) -> [[AccountMenuItem]] {
    var account = [
      AccountMenuItem(id: "profile", title: Vocabulary.menuProfile, path: Vocabulary.Path.profile)
    ]
    if identity?.features.isOn(.passwordAuth) == true {
      account.append(
        AccountMenuItem(
          id: "change-password", title: Vocabulary.menuChangePassword,
          path: Vocabulary.Path.changePassword))
    }
    account.append(
      AccountMenuItem(
        id: "connections", title: Vocabulary.menuMyConnections, path: Vocabulary.Path.connections))
    if browserLinkVisible(.canUserMemory, for: identity) {
      account.append(
        AccountMenuItem(
          id: "memories", title: Vocabulary.menuWhatAgnesRemembers,
          path: Vocabulary.Path.memories))
    }

    var work: [AccountMenuItem] = []
    if browserLinkVisible(.canArtifacts, for: identity) {
      work.append(
        AccountMenuItem(
          id: "watches", title: Vocabulary.menuMyWatches, path: Vocabulary.Path.artifactWatches))
    }
    if browserLinkVisible(.canPersonalAgent, for: identity) {
      work.append(
        AccountMenuItem(
          id: "personal-agent", title: Vocabulary.menuYourArtifactAgent,
          path: Vocabulary.Path.personalAgent))
    }
    work.append(
      AccountMenuItem(
        id: "reports", title: Vocabulary.menuMyReports, path: Vocabulary.Path.myReports))
    work.append(
      AccountMenuItem(
        id: "activity", title: Vocabulary.menuMyActivity, path: Vocabulary.Path.activity))

    var help = [
      AccountMenuItem(
        id: "documentation", title: Vocabulary.menuDocumentation,
        path: Vocabulary.Path.documentation),
      AccountMenuItem(
        id: "whats-new", title: Vocabulary.menuWhatsNew,
        path: identity?.features.isOn(.canAgnesFeatures) == true
          ? Vocabulary.Path.featuresWhatsNew : Vocabulary.Path.whatsNew),
    ]
    if identity?.features.isOn(.canNews) == true {
      help.append(AccountMenuItem(id: "news", title: Vocabulary.menuNews, path: Vocabulary.Path.news))
    }
    let brand = identity?.brand.short ?? ""
    help.append(
      AccountMenuItem(
        id: "connect",
        title: Vocabulary.railTakeToYourTools(
          brand: brand.isEmpty ? Vocabulary.brandDefaultName : brand),
        path: Vocabulary.Path.howItWorksConnect))
    return [account, work, help]
  }
}

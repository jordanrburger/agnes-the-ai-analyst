import AgnesCore
import Foundation

enum PhoneText {
  static let brand = Vocabulary.brandDefaultName
  static let signInTitle = "Sign in to \(brand)"
  static let signInLede = "Type the address of your \(brand) server. You confirm the sign-in in your browser."
  static let instanceLabel = "Server"
  static let instancePlaceholder = "agnes.example.com"
  static let signInButton = "Sign in"
  static let signingIn = "Signing in…"
  static let signOut = Vocabulary.accountSignOut
  static let signOutConfirm = "Sign out of \(brand) on this iPhone?"
  static let signOutNotConfirmed =
    "You are signed out on this iPhone, but the server did not confirm that the token was revoked. Revoke it in your profile on the web if you no longer trust this device."
  static let sessionExpired = "Your sign-in is no longer valid. Sign in again."
  static let insecureInstance = "The server must use https."
  static let invalidInstance = "That does not look like a server address."
  static let signInFailed = "Sign-in did not finish. Try again."
  static let agentsTitle = Vocabulary.agentsTitle
  static let agentsEmpty = "No agents you can talk to yet."
  static let unread = "Unread"
  static let pickAgent = "Choose an agent to see the conversation here."
  static let pickArtifact = "Choose an artifact to read it here."
  static let pickNeedsYou = "Artifacts you open from this list appear here."
  static let mainConversation = Vocabulary.agentsTopicMainConversation
  static let newTopic = Vocabulary.railNewTopic
  static let newTopicEllipsis = "New topic…"
  static let topicTitlePrompt = "Topic title"
  static let create = Vocabulary.railCreateTopic
  static let cancel = "Cancel"
  static let topicsMenu = "Conversation and topics"
  static let composerPlaceholder = Vocabulary.chatComposerPlaceholder
  static let send = "Send"
  static let stop = Vocabulary.chatStop
  static let reconnecting = "Reconnecting…"
  static let offline = "Offline"
  static let loadEarlier = Vocabulary.chatLoadEarlier
  static let working = "Working…"
  static let stopped = "Stopped"
  static let interrupted = "This answer was interrupted before it finished."
  static let turnPaused =
    "This answer was paused to prevent runaway spend: it was using an unusually large amount of AI in one go. Any background tasks it had started were stopped. Send \"continue\" to pick up where it left off."
  static let interruptedBeforeWriting = "This answer was interrupted before \(brand) wrote anything. Ask again to retry."
  static let messageNotConfirmed =
    "Your last message may not have been sent. Check the conversation, then send it again if it is missing."
  static let messageNotSent = "Your message was not sent. Try again."
  static let savedNotDelivered = "Your message was saved, but the agent did not receive it."
  static let oneAtATime = "Wait for the previous message to be confirmed."
  static let conversationUnavailable = "This conversation is no longer available."
  static let sessionPluginsChanged =
    "This conversation's plugins have changed. Its history stays readable; start a new topic to keep working."
  static let sessionAwaitingImport =
    "This conversation was started before chat on this server was upgraded, and its files have not been moved over yet. Its history stays readable; start a new topic to keep working."
  static let agentDeleted =
    "This conversation's agent was deleted. Its history stays readable; start a new conversation to keep working."
  static let sessionRuntimeUnavailable = "This conversation could not start right now. Try again in a moment."
  static let conversationRefused = "Could not get back to this conversation. Try again in a moment."
  static let topicsOffNoWayForward =
    "To start a new conversation with this agent here, an administrator needs to turn on topics."
  static let account = "Account"
  static let retry = Vocabulary.retryButton
  static let pushExplainerTitle = "Stay in the loop"
  static let pushExplainerBody = "Get notified when an agent answers or needs your approval."
  static let pushExplainerAllow = "Turn on notifications"
  static let enableNotifications = "Turn on notifications"
  static let pushExplainerLater = "Not now"
  static let pushUnavailable = "Notifications are not set up on this server."
  static let notificationUnavailable = "That conversation is no longer available."
  static let pushReview = "Review"
  static let pushRemind = "Remind me in 5 min"
  static let pushApprove = "Approve"
  static let pushDeny = "Deny"
  static let decideOpenToCheck = "Open \(brand) to check"
  static let decideDecidedHere = "Already decided on this phone"
  static func decideSent(_ agent: String) -> String { "Sent to \(agent)" }
  static let decideAlreadyAnswered = "Already answered — open to check"
  static let decideNoLongerWaiting = "No longer waiting"
  static let approveCheckReason = "Confirm it is you to approve this."
  static let approveNotConfirmed = "Not confirmed, so nothing was sent."
  static let approveNeedsPasscode = "Set a passcode on this iPhone to approve this here, or approve it on the web."
  static let approvalAgent = "Agent"
  static let approvalTool = "Tool"
  static let approvalWhatHappens = "What will happen"
  static let approvalReason = "Why"
  static let itemUnavailable = "That item is no longer available. Here is what needs you now."
  static let cardUnavailable = "That request is no longer available in this conversation."
  static let itemHandled = "That was already handled. Here is what needs you now."
  static let notifications = "Notifications"
  static let alertEverything = "Everything"
  static let alertNeedsYou = "Only what needs me"
  static let needsYouTitle = Vocabulary.desktopAgentStatusNeedsYou
  static let needsYouEmptyTitle = "Nothing needs you right now"
  static let needsYouEmptyBody =
    "Questions from agents, approvals and other work waiting on you appear here. Handling it clears it; reading it does not."

  static let needsYouChatApproval = "Approval in chat"
  static let needsYouChatQuestion = "Question in chat"

  static let artifactsTitle = Vocabulary.railArtifacts
  static let appsTitle = "Apps"
  static let searchArtifacts = "Search artifacts"
  static let searchApps = "Search apps"
  static let scopeAll = "All"
  static let scopeMine = "Mine"
  static let scopeShared = "Shared with me"
  static let scopeWatching = "Watching"
  static let scopePicker = "Show"
  static let sortMenu = "Sort"
  static let sortRelevance = "Relevance"
  static let sortUpdated = "Last edited"
  static let sortCreated = "Created"
  static let sortTitle = "Title"
  static let continueTitle = "Continue"
  static let continueReading = "Continue reading"
  static let recentTitle = "Recently opened"
  static let recentEmpty = "Artifacts you open appear here."
  static let seeAll = "All"
  static let spacesTitle = "Spaces"
  static let searchSpaces = "Search Spaces by name"
  static let noSpaceMatches = "No Spaces match that name."
  static let spacesEmpty = "No Spaces you can open yet."
  static let updatedSinceOpened = "Updated since you opened"
  static let today = "Today"
  static let yesterdayHeader = "Yesterday"
  static let filters = "Filters"
  static let filterOwner = "Owner"
  static let filterStatus = "Status"
  static let filterLabel = "My label"
  static let filterTag = "Tag"
  static let filterData = "Data"
  static let filterAny = "Any"
  static let statusDraft = "Draft"
  static let statusFinal = "Final"
  static let dataLive = "Live data"
  static let dataStatic = "Static"
  static let showResults = "Show results"
  static let resetFilters = "Reset"
  static let clearFilters = "Clear filters"
  static let searchAllArtifacts = "Search all artifacts"
  static let noFilterMatches = "No artifacts match these filters."
  static let noFacetValues = "Nothing to choose here."
  static let viewEmpty = "No artifacts here yet."
  static let wordsOnly = "Ranked by words only. This search didn't use meaning ranking."
  static let searchPartial = "The search ran out of time, so the order and the passages can be less exact."
  static let refreshFailed = "Could not refresh."
  static let moreFailed = "Could not load more."
  static let searchOnPhone = "Search on this phone"
  static let chooseFromSpace = "Choose an artifact from the list of this Space."
  static let sortHint = "Changes the order of the list"

  static func allCount(_ count: Int) -> String { "All \(count)" }
  static func artifactCount(_ count: Int) -> String { count == 1 ? "1 artifact" : "\(count) artifacts" }
  static func showCount(_ count: Int) -> String { count == 1 ? "Show 1 result" : "Show \(count) results" }
  static func filterCount(_ count: Int) -> String { count == 0 ? filters : "\(filters), \(count) active" }
  static func removeFilter(_ kind: String, _ value: String) -> String { "Remove filter \(kind): \(value)" }
  static func opened(_ stamp: String) -> String { "Opened \(stamp)" }
  static func asOf(_ stamp: String) -> String { "As of \(stamp)" }
  static let untitled = "Untitled"
  static let artifactsEmptyTitle = "No artifacts yet"
  static let artifactsEmptyBody =
    "Artifacts you make or that others share with you appear here. Ask an agent to make one, or publish one on the web."
  static let appsEmptyTitle = "No apps yet"
  static let appsEmptyBody = "Apps you deploy or that others share with you appear here. Apps are set up on the web."
  static let noArtifactMatches = "No artifacts match your search."
  static let noAppMatches = "No apps match your search."
  static let clearSearch = "Clear search"
  static let searching = Vocabulary.searchSearching
  static let loadFailed = "Could not load the list."
  static let tryAgain = "Try again"
  static let contents = "Contents"
  static let homePage = "Home Page"
  static let openInSafari = "Open in Safari"
  static let open = "Open"
  static func openDestination(_ destination: String) -> String { "Open \(destination)?" }
  static let openInBrowser = "Open in Browser"
  static let notNow = "Not now"
  static let continueButton = "Continue"

  static func linkTitle(_ question: LinkQuestion) -> String {
    switch question {
    case .leave, .noAccount: "Open this artifact?"
    case .choose: "Open with which server?"
    case .signInAgain: "Sign in again?"
    case .leaveForSignIn: "Leave this conversation?"
    case .unreachable: "Not opened"
    }
  }

  static func linkMessage(_ question: LinkQuestion) -> String {
    switch question {
    case .leave(let title): "\(title) replaces what is on screen. Anything you have not sent there may be lost."
    case .choose: "More than one of your servers has this link."
    case .noAccount: "This app is not signed in to a server that has this artifact. You can open it in the browser."
    case .signInAgain(let origin, _): serverSessionEnded(ServerDisplay.host(origin))
    case .leaveForSignIn: "Signing in leaves what is open here. A message you have not sent will be lost."
    case .unreachable(let message): message
    }
  }

  private static func serverSessionEnded(_ host: String) -> String {
    "Your sign-in to \(host) is no longer valid. Sign in again, or open the artifact in the browser."
  }

  static let openingArtifact = "Opening the artifact"
  static let spaceIndexEmpty = "This Space has no artifacts you can open yet."
  static let spaceIndexLocked = "You do not have access"
  static let spaceIndexRequestAccess = "Request access in Safari"
  static let artifactPageMissing = "This Page of the artifact could not be found."
  static let share = "Share"
  static let artifactFailed = "Could not open this artifact."
  static let artifactNoVersion = "This artifact has no published version yet."
  static let artifactNoReader = "This server does not show artifacts outside the web yet."
  static let appOpensInSafari = "Opens in Safari."
  static let appNotHttps = "This app's address does not use https, so it cannot be opened from the iPhone."
  static let artifactProtected =
    "This artifact is protected with a password. Open it in Safari to unlock and read it."
  static let artifactSignInAgain = "The reader did not accept this sign-in. Try again, or open it in Safari."
  static let justNow = "just now"
  static let yesterday = "yesterday"
  static let space = "Space"
  static let moreTitle = "More"
  static let openAgnesInSafari = "Open \(brand) in Safari"
  static let onTheWeb = "On the web"
  static let pagesOpenInSafari = "Pages open in Safari. Safari may ask you to sign in to this server once."
  static let webSettings = "Settings"
  static let webKnowledge = "Knowledge"
  static let webWorkflows = "Workflows"
  static let webDocumentation = "Documentation"
  static let webWhatsNew = "What's new"
  static let settingsPath = "/settings"
  static let libraryPath = "/library"
  static let knowledgePath = "/knowledge"
  static let workflowsPath = "/workflows"

  static let servers = "Servers"
  static let addServer = "Add server"
  static let addServerTitle = "Add a server"
  static let addServerLede =
    "Type the address of another \(brand) server. You stay signed in to the servers you already use."

  static func signOutOf(_ host: String) -> String { "Sign out of \(host)" }

  static func signOutFailed(_ host: String) -> String { "Could not sign out of \(host). Try again." }

  static func signOutServerConfirm(_ host: String) -> String {
    "Sign out of \(host) on this iPhone? You stay signed in to your other servers."
  }

  static func serverSessionExpired(_ host: String) -> String {
    "Your sign-in to \(host) is no longer valid. Add it again from your profile menu."
  }

  static func serverTitle(_ host: String, newCount: Int?) -> String {
    guard let newCount, newCount > 0 else { return host }
    return "\(host) (\(newCount))"
  }

  static func newOnServer(_ count: Int, host: String) -> String { "\(count) new on \(host)" }

  static let newItem = "New"
  static let switchesServer = "Switches to this server."

  static func appUnavailable(_ state: String?) -> String {
    state.map { "This app cannot be opened right now: it is \($0.lowercased())." }
      ?? "This app cannot be opened right now."
  }

  static func minutesAgo(_ minutes: Int) -> String { "\(max(1, minutes)) min ago" }
  static func hoursAgo(_ hours: Int) -> String { "\(max(1, hours)) h ago" }

  static func inSection(_ heading: String) -> String { "In \(heading)" }

  static func steps(_ count: Int) -> String {
    count == 1 ? Vocabulary.chatStepsOne : Vocabulary.chatStepsCount(count: count)
  }

  static let homeTitle = "Home"
  static let teamTitle = "Team"
  static let todayTitle = "Today"
  static let monitoredTitle = "Monitored indicators"
  static let pickHome = "Artifacts you open from Home appear here."
  static let showAllNeedsYou = "Show all"
  static let nothingWaiting = "Nothing is waiting for you."
  static let homeMenu = "Apps and more"
  static let done = "Done"
  static let noMonitored = "Nothing monitored yet. Pin numbers to Home on the web to see them here."
  static let numberUnavailable = "No value right now"
  static let numberStale = "Out of date"
  static let percentPoints = "pts"
  static let newFinding = "New finding"
  static let allDay = "All day"
  static let noMeetingsLeft = "No meetings today."
  static let noOpenIssues = "No open issues assigned to you."
  static let connectOnWeb = "Connect on the web"
  static let homeWebPath = "/dashboard"
  static let preparingBrief = "Preparing a brief…"
  static let nothingNew = "Nothing new since last time."
  static let briefGone = "This is no longer on today’s list."
  static let briefNotConfigured = "Briefs need a server-side model. An admin can set one up."
  static let briefFailed = "The brief couldn’t be prepared right now."
  static let briefTitle = "Brief"
  static let askAgnes = "Ask \(brand)"
  static let askAgnesHint = "Starts a new conversation with \(brand)."
  static let askAgnesAboutHint = "Starts a new conversation with \(brand) about this artifact."
  static let agnesComposerPrompt = "Ask \(brand) anything"
  static let agnesRemoveArtifact = "Remove the artifact link"
  static let agnesUnavailable =
    "New conversations can’t be started from here on this server. Open Team to talk to an agent."
  static let agnesUncertain =
    "It is not clear whether the conversation was started. Press Send again to check first, so nothing is sent twice."
  static let agnesCheckTeam = "Check Team before sending again."
  static let agnesNoDefaultAgent = "This server has no default agent to ask. Open Team to choose an agent."

  static func agnesAbout(_ title: String) -> String { "About \(title)" }

  static func briefLimited(_ seconds: Int?) -> String {
    seconds.map { "Several briefs were just prepared. Try again in \($0) seconds." }
      ?? "Several briefs were just prepared. Try again in a moment."
  }

  static func preparedAt(_ when: String) -> String { "Prepared \(when)" }

  static func lastLoaded(_ when: String) -> String { "Last loaded \(when)" }

  static func dayNotConnected(_ kind: DayKind) -> String {
    kind == .meetings ? "Your calendar is not connected." : "Your issue tracker is not connected."
  }

  static func dayExpired(_ kind: DayKind) -> String {
    kind == .meetings ? "Your calendar sign-in has expired." : "Your issue tracker sign-in has expired."
  }

  static func dayUnavailable(_ kind: DayKind) -> String {
    kind == .meetings ? "Your calendar can’t be read here." : "Your issues can’t be read here."
  }

  static func dayFailed(_ kind: DayKind) -> String {
    kind == .meetings ? "Your calendar couldn’t be read right now." : "Your issues couldn’t be read right now."
  }
}

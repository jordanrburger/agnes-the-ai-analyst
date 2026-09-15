import Foundation

/// Readable aliases for generated keys whose catalog name carries a
/// `desktop.` prefix. One file, so the generated output stays untouched.
extension Vocabulary {
  public static let accountSignOut = desktopSignOut
  public static let accountSignOutConfirmation = desktopSignOutConfirmation
  public static let accountSignIn = desktopSignIn
  public static let accountSignedInTitle = desktopSignedInTitle
  public static let accountSignedOutLede = desktopSignedOutLede
  public static let accountSignedOutShort = desktopSignedOutShort
  public static let accountAdminTag = railAdminTag
  public static let chatSuggestionsFailed = desktopSuggestionsFailed
  public static let chatGeneratedFilesUnavailable = desktopGeneratedFilesUnavailable
  public static let chatCopying = desktopCopying
  public static let chatOfflineNotice = desktopOfflineNotice
  public static let chatAnsweringElsewhere = desktopAnsweringElsewhere
  public static let chatSendRejected = desktopSendRejected
  public static let chatDeletedOnTheWeb = desktopDeletedOnTheWeb
  public static let libraryMoreFiltersOnTheWeb = desktopLibraryMoreFiltersOnTheWeb
  public static let libraryOpenOnTheWeb = desktopLibraryOpenOnTheWeb
  public static let libraryAccessLocked = desktopLibraryAccessLocked
  public static let libraryDetailVersion = desktopLibraryDetailVersion
  public static let libraryDetailTagline = desktopLibraryDetailTagline
  public static let libraryDetailUseCases = desktopLibraryDetailUseCases
  public static let libraryDetailSkills = desktopLibraryDetailSkills
  public static let libraryDetailAgents = desktopLibraryDetailAgents
  public static let libraryDetailCommands = desktopLibraryDetailCommands
  public static let libraryDetailMcpServers = desktopLibraryDetailMcpServers
  public static let libraryDetailTables = desktopLibraryDetailTables
  public static let libraryDetailState = desktopLibraryDetailState
  public static let libraryDetailUrl = desktopLibraryDetailUrl

  /// A `let` alias would drop the generated function's argument label
  /// (assigning a function value erases labels), so this one stays a thin
  /// wrapper function instead.
  public static func libraryAgentsUseItWithCount(count: CustomStringConvertible) -> String {
    desktopLibraryAgentsUseItWithCount(count: count)
  }
  public static let opensInYourBrowser = desktopOpensInYourBrowser
  public static let agentsManage = desktopManageAgent
  public static let desktopUpdateCLI = desktopUpdateCli
  public static let developerMenu = desktopDeveloper
  public static let developerShowTools = desktopDeveloperShowTools
  public static let developerShowChatInspector = desktopDeveloperShowChatInspector
  public static let developerCommandSurface = desktopDeveloperCommandSurface
  public static let developerOneShotRun = desktopOneShotRun
  public static let developerOneShotRunLede = desktopOneShotRunLede
  public static let cliNotFound = desktopCliNotFound
  public static let commonLoading = desktopLoading
}

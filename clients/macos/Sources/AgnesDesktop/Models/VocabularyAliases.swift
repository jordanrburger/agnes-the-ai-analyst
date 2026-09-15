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
  // libraryDetailUseCases/Skills/Agents/Commands/McpServers/Tables need no
  // alias: review fix round 1 Important 8 moved them from `desktop_only` to
  // `keys` (verified web literals), so the generator already emits those
  // exact names without a "desktop" prefix.
  public static let libraryDetailState = desktopLibraryDetailState
  public static let libraryDetailUrl = desktopLibraryDetailUrl
  public static let libraryViewTable = desktopLibraryViewTable
  public static let libraryViewGrid = desktopLibraryViewGrid
  public static let libraryLoadFailed = desktopLibraryLoadFailed
  public static let agentsLoadFailed = desktopAgentsLoadFailed
  public static let retryButton = desktopRetry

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
  public static let chatStartNewConversation = desktopChatStartNewConversation
  public static let chatNewConversation = desktopChatNewConversation
  public static let chatRefreshHistory = desktopChatRefreshHistory
  public static let chatContinueAnyway = desktopChatContinueAnyway
  public static let chatReconnect = desktopChatReconnect
  // chatUploadTableNamePlaceholder/chatUploadConfirm need no alias: fix
  // round 1, Important 5 promoted them from desktop_only to verified `keys`
  // entries (chat.html DOES render both), so the generator already emits
  // those exact names without a "desktop" prefix.
  public static let chatMessageTruncated = desktopChatMessageTruncated
  public static let chatHistoryTruncatedNotice = desktopChatHistoryTruncatedNotice
  public static let chatReadOnlyNotice = desktopChatReadOnlyNotice
  // Fix round 1, Important 4: chat.send moved to desktop_only — the web's
  // send button is aria-label only, not verified rendered text.
  public static let chatSend = desktopChatSend
}

import AgnesCore
import Foundation

enum PhoneText {
  static let brand = Vocabulary.brandDefaultName
  static let signInTitle = "Sign in to \(brand)"
  static let signInLede = "Type the address of your \(brand) instance. You confirm the sign-in in your browser."
  static let instanceLabel = "Instance"
  static let instancePlaceholder = "agnes.example.com"
  static let signInButton = "Sign in"
  static let signingIn = "Signing in…"
  static let signOut = Vocabulary.accountSignOut
  static let signOutConfirm = "Sign out of \(brand) on this iPhone?"
  static let signOutNotConfirmed =
    "You are signed out on this iPhone, but the server did not confirm that the token was revoked. Revoke it in your profile on the web if you no longer trust this device."
  static let sessionExpired = "Your sign-in is no longer valid. Sign in again."
  static let insecureInstance = "The instance must use https."
  static let invalidInstance = "That does not look like an instance address."
  static let signInFailed = "Sign-in did not finish. Try again."
  static let agentsTitle = Vocabulary.agentsTitle
  static let agentsEmpty = "No agents you can talk to yet."
  static let unread = "Unread"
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
  static let account = "Account"
  static let retry = Vocabulary.retryButton
  static let pushExplainerTitle = "Stay in the loop"
  static let pushExplainerBody = "Get notified when an agent answers or needs your approval."
  static let pushExplainerAllow = "Turn on notifications"
  static let enableNotifications = "Turn on notifications"
  static let pushExplainerLater = "Not now"
  static let pushUnavailable = "Notifications are not set up on this instance."
  static let notificationUnavailable = "That conversation is no longer available."

  static func steps(_ count: Int) -> String {
    count == 1 ? Vocabulary.chatStepsOne : Vocabulary.chatStepsCount(count: count)
  }
}

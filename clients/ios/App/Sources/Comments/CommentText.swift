import Foundation

enum CommentText {
  static let title = "Comments"
  static let open = "Open"
  static let addressed = "Addressed"
  static let dismissed = "Dismissed"
  static let filter = "Status"
  static let onPassages = "On passages"
  static let onDocument = "On the whole document"
  static let ownOnly = "You see only your comments."
  static let stale = "This passage has changed"
  static let unknownAuthor = "a reader"
  static let loadFailed = "Could not load the comments."
  static let unavailable = "Comments on this artifact are not available to you."
  static let commentOnDocument = "Comment on the whole document"
  static let notAllowed =
    "You cannot comment on this artifact. Its owner decides who may comment, and an artifact in the trash takes no new comments."
  static let post = "Post"
  static let replyPlaceholder = "Reply…"
  static let commentPlaceholder = "Write a comment…"
  static let mention = "Mention someone"
  static let posted = "Posted"
  static let sending = "Posting…"
  static let checking = "Checking whether it was posted…"
  static let notPosted = "It does not appear to have been posted. Your text is kept."
  static let couldNotCheck = "Could not check whether it was posted. Your text is kept."
  static let edit = "Edit"
  static let draftNotSaved = "This draft could not be saved on this iPhone."
  static let dismiss = "Dismiss"
  static let reopen = "Reopen"
  static let withdraw = "Withdraw"
  static let markAddressed = "Mark addressed"
  static let note = "Note (optional)"
  static let threadGone = "This comment is no longer available."
  static let refused = "You are not allowed to do that any more."
  static let closed = "Commenting here is no longer open to you. Your text is kept."
  static let targetGone = "What this comment is about is no longer available. Your text is kept."
  static let tooMany = "Too many comments for now. Your text is kept; try again later."
  static let notPostedPrefix = "Not posted."
  static let noVersion = "The current version could not be read. Try again."
  static let cannotPost = "This cannot be posted right now. Your text is kept; try again in a moment."
  static let notSavedNotPosted = "Not posted: this iPhone could not save what it needs to post it safely. Try again."
  static let unreachableNotPosted = "Not posted: could not reach the server. Your text is kept; try again."
  static let earlierPosted = "Your earlier text was already posted. Post to add what is in the box as another comment."
  static let tooManyMentions = "You can mention at most \(CommentLimits.mentions) people in one comment."
  static let savedText = "Your unsent text"
  static let back = "Back"
  static let done = "Done"
  static let passageRefused = "The quoted passage is not in this version's text. Your text is kept."
  static let replyInstead = "Reply instead"
  static let useDocument = "Comment on the whole document with the quote"
  static let documentBusy = "Your comment on the whole document is still being posted. Try again in a moment."
  static let mentionsConflict =
    "The two comments mention people under the same name, so they were not joined. Both are kept; delete those names from the text of one."
  static let otherVersion =
    "Your unsent comment on the whole document is about another version, so the two were not joined. Both are kept; post or discard that one first."
  static let tooManyToJoin =
    "Together the two comments mention more than 20 people, so they were not joined. Both are kept; remove some mentions."
  static let comment = "Comment"
  static let commentOnPassage = "Comment on this passage"
  static let commentOnPhrase = "Comment on a phrase"
  static let phrase = "Words from the text"
  static let phraseMissing = "These words are not in the text on screen."
  static let phraseAmbiguous = "These words appear more than once. Add the words around them."
  static let textUnreadable = "The text on screen could not be read. Comment on the whole document instead."
  static let showInText = "Show in text"
  static let notInText = "This passage is not in the text on screen."
  static let severalInText = "This passage appears more than once in the text on screen, so it is not marked there."
  static let notVisible =
    "This passage is not visible on screen now. It may be in another language or in a closed section."
  static let unsentPassages = "Unsent on passages"
  static let linkUnresolved = "The linked comment could not be found here. These are the comments of this Page."
  static let send = "Send"
  static let sendsWhenOnline = "Sends when you are online."
  static let keptUnconfirmed = "Your text is kept. An earlier attempt may have been sent, so open it and press Post when you are online."
  static let notQueued = "Not queued: this iPhone could not save it. Your text is still in the box; try again."
  static let laterOff = "Sending comments written without a connection is turned off on this server. Open it and press Post."
  static let tooManyLater = "Too many comments for now. It is sent again later."
  static let waitingTitle = "Waiting to be posted"
  static let waitingHint = "A comment that says Not sent is posted only after you open it and press Post."
  static let waitingOffline = "A comment that says Not sent is sent only after you open it and press Send."
  static let waitingSoon = "Being sent soon"
  static let mayHaveBeenSentShort = "May not have been sent."
  static let mayHaveBeenSent = "May not have been sent. Open it to check and to post it."
  static let notSent = "Not sent"
  static let notQueuedHint = "Not sent. Press Send to send it when you are online."
  static let sentDiscardTitle = "It may already have been posted. Discard the text on this iPhone?"
  static let discardFailed = "It could not be removed from this iPhone. Try again."
  static let discard = "Discard"
  static let copyText = "Copy text"
  static let noneWaiting = "No comments are waiting."
  static let discardTitle = "Discard this unsent comment?"
  static let passageGone = "The passage is not in the text on screen now."
  static let keepForLater = "Keep for later"
  static let otherPage = "On another Page"
  static let reply = "Reply"
  static let tooLong = "This comment is too long."

  static func action(_ action: CommentAction) -> String {
    switch action {
    case .markAddressed: markAddressed
    case .dismiss: dismiss
    case .reopen: reopen
    case .withdraw: withdraw
    }
  }

  static func empty(_ status: CommentStatus) -> String { "No \(status.title.lowercased()) comments." }

  static func buttonLabel(_ open: Int?, waiting count: Int = 0) -> String {
    ([open.map { "\(title), \($0) open" } ?? title] + (count > 0 ? ["\(count) waiting to be posted"] : []))
      .joined(separator: ", ")
  }

  static func replies(_ count: Int) -> String { count == 1 ? "1 reply" : "\(count) replies" }

  static func onThisPassage(_ count: Int) -> String {
    count == 1 ? "1 comment on this passage" : "\(count) comments on this passage"
  }

  static func state(_ state: WaitingComment.State, offline: Bool) -> String {
    switch state {
    case .notSent: notSent
    case .queued(let reason): reason ?? (offline ? sendsWhenOnline : waitingSoon)
    case .sending: sending
    case .unconfirmed(let reason): reason.map { "\(mayHaveBeenSentShort) \($0)" } ?? mayHaveBeenSent
    case .refused(let reason): reason
    }
  }

  static func sentByItself(_ count: Int) -> String {
    count == 1 ? "1 comment written without a connection was posted." : "\(count) comments written without a connection were posted."
  }

  static func refusedByItself(_ count: Int) -> String {
    count == 1
      ? "1 comment written without a connection could not be posted. Its text is kept with the artifact."
      : "\(count) comments written without a connection could not be posted. Their text is kept with the artifacts."
  }

  static func signOutRemoves(_ count: Int) -> String {
    count == 1 ? "1 comment that was not posted will be removed." : "\(count) comments that were not posted will be removed."
  }

  static func waiting(_ count: Int) -> String { count == 1 ? "1 comment waiting" : "\(count) comments waiting" }

  static func version(_ number: Int) -> String { "version \(number)" }

  static func addressedIn(_ number: Int) -> String { "Addressed in version \(number)" }

  static func markAddressedIn(_ number: Int) -> String { "Mark addressed in version \(number)" }

  static func notePrefix(_ note: String) -> String { "Note: \(note)" }

  static func scope(_ target: CommentTarget) -> String {
    "\(target.artifactTitle) · \(target.pageTitle) · \(version(target.version))"
  }

  static func startedOn(_ started: Int, shown: Int) -> String {
    "Written on version \(started), you are reading version \(shown)."
  }

  static func useVersion(_ number: Int) -> String { "Comment on version \(number) instead" }

  static func removeMention(_ name: String) -> String { "Remove the mention of \(name)" }
}

import Foundation

enum OfflineText {
  static let scope = "On this phone"
  static let save = "Save for offline"
  static let saveAgain = "Save again"
  static let saving = "Saving…"
  static let stop = "Stop saving"
  static let saved = "Saved on this phone"
  static let partlySaved = "Partly saved on this phone"
  static let remove = "Remove from this phone"
  static let keep = "Keep on this phone"
  static let savedByYou = "Saved by you"
  static let recentlyRead = "Recently read"
  static let settings = "Offline"
  static let savesAutomatically = "Save what I read"
  static let savesAutomaticallyHint =
    "The Page you read for 5 seconds is kept on this phone, so you can open it without a connection."
  static let storage = "On this phone"
  static let removeRecent = "Remove recently read"
  static let removeAll = "Remove all"
  static let removeRecentTitle = "Remove recently read artifacts from this phone?"
  static let removeRecentMessage = "Artifacts you saved yourself stay."
  static let removeAllTitle = "Remove all saved artifacts from this phone?"
  static let removeAllMessage = "This also removes the artifacts you saved yourself. Nothing changes on the server."
  static let turnOffTitle = "Also remove recently read artifacts?"
  static let turnOffMessage = "The app stops saving what you read. Artifacts you saved yourself stay."
  static let turnOffRemove = "Turn off and remove"
  static let turnOffKeep = "Turn off and keep"
  static let update = "Update"
  static let updateAvailable = "Update available"
  static let more = "More"
  static let didNotOpen = "This saved copy did not open. Try again."

  static func state(_ copy: OfflineCopy) -> String {
    if copy.access != .open { return locked(copy.access) }
    if copy.outdated { return updateAvailable }
    return copy.manifest.isPartial ? partlySaved : saved
  }

  static let mediaNotSaved = "Not saved on this phone"
  static let notSaved = "Not saved on this phone. Open it when you have a connection."
  static let pageNotSaved = "This Page is not saved on this phone. Open it when you have a connection."
  static let cannotShow = "This saved copy cannot be shown safely on this phone, so it stays closed."
  static let closed =
    "The server may no longer let you read this artifact, so its saved copy is closed. Try again when you have a connection."
  static let turnedOff =
    "Saved copies are turned off on this server, so this one is closed and removed. Try again to open the artifact online."
  static let emptyTitle = "Nothing saved yet"
  static let emptyBody =
    "Open an artifact and choose \(save) to read it without a connection. Pages you read are kept here too when \(savesAutomatically) is on under \(PhoneText.moreTitle)."
  static let offlineList = "No connection to the server. These are the artifacts saved on this phone."
  static let onlyCurrent = "You are reading an older version. Only the current version can be saved."
  static let noMatches = "No saved artifacts match your search."

  static func banner(version: Int, checkedAt: Date) -> String {
    "Saved copy, version \(version), \(checked(checkedAt))"
  }

  static func checked(_ date: Date) -> String { "checked \(stamp(date))" }

  static func stamp(_ date: Date, now: Date = Date()) -> String {
    let formatter = RelativeDateTimeFormatter()
    formatter.unitsStyle = .full
    return now.timeIntervalSince(date) < 60 ? PhoneText.justNow : formatter.localizedString(for: date, relativeTo: now)
  }

  static func size(_ bytes: Int) -> String {
    ByteCountFormatter.string(fromByteCount: Int64(bytes), countStyle: .file)
  }

  static func gaps(_ gaps: [OfflineGap: Int]) -> String {
    let parts = OfflineGap.allCases.compactMap { gap -> String? in gaps[gap].map { part(gap, $0) } }
    return parts.isEmpty ? "" : "Not saved: \(parts.joined(separator: ", "))."
  }

  private static func part(_ gap: OfflineGap, _ count: Int) -> String {
    func many(_ one: String, _ more: String) -> String { count == 1 ? "1 \(one)" : "\(count) \(more)" }
    switch gap {
    case .resource: return many("part of the page", "parts of the page")
    case .media: return many("video or audio file", "video or audio files")
    case .attachment: return many("attached file", "attached files")
    case .size: return many("file that is too large", "files that are too large")
    case .page: return many("Page of another kind", "Pages of another kind")
    case .script: return many("part a script asks for", "parts a script asks for")
    case .unchecked: return "interactive parts the app could not check"
    }
  }

  static func locked(_ access: OfflineAccess) -> String {
    switch access {
    case .open: saved
    case .unchecked, .overdue:
      "The app could not check this saved copy for 7 days, so it is locked. Connect to the server to open it."
    case .suspended:
      "This artifact or who can read it has changed, so its saved copy is locked. Connect to the server to save it again."
    case .signIn: "Your sign-in to this server has expired, so its saved copies are locked. Connect and sign in again."
    case .expired: "This artifact has expired, so its saved copy is locked."
    case .clock:
      "The phone's clock went back, so this saved copy is locked. Connect to the server to open it."
    }
  }

  static func refused(_ refusal: OfflineRefusal) -> String {
    switch refusal {
    case .turnedOff: "Saving artifacts on the phone is turned off on this server."
    case .lessComplete: "The current version could not be saved completely, so the copy you have was kept. \(updateAvailable)."
    case .notOffered: "This server does not offer saving artifacts on the phone."
    case .password: "Artifacts protected with a password cannot be saved on this phone."
    case .liveData: "Artifacts with live data cannot be saved on this phone."
    case .sheet: "Sheets cannot be saved on this phone."
    case .space: "Spaces that open on their list cannot be saved on this phone yet. Open an artifact in it to save that one."
    case .trashed: "This artifact is in the trash, so it cannot be saved."
    case .expired: "This artifact has expired, so it cannot be saved."
    case .noVersion: PhoneText.artifactNoVersion
    case .unknownServer: "This server describes the artifact in a way this app does not know, so it was not saved."
    case .changed: "The artifact changed while it was being saved. Try again."
    case .superseded: "Saving stopped because this artifact or who can read it may have changed. Try again."
    case .reader: "The server did not let the app read this artifact for saving. Try again."
    case .credential: "The artifact contains something that looks like a sign-in token, so it was not saved."
    case .tooLarge: "This artifact is too large to save on this phone."
    case .noPasscode: "Set a passcode on this iPhone first. Without one, saved copies would not be protected."
    case .noSpace: "There is not enough free space on this iPhone. Saving needs 500 MB free."
    case .storage: "The copy could not be written on this iPhone. Try again."
    case .protection: cannotShow
    case .offline: "The server could not be reached. Try again when you have a connection."
    case .busy: "The server is busy. Try again in a moment."
    case .denied: "You cannot open this artifact any more, so it was not saved."
    }
  }
}

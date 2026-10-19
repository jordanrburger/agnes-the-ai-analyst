import Foundation

public enum ConversationTimeFormatting {
  public static func parse(_ iso: String) -> Date? {
    let withFractionalSeconds = ISO8601DateFormatter()
    withFractionalSeconds.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    if let date = withFractionalSeconds.date(from: normalizedFractionalSeconds(iso)) {
      return date
    }
    let withoutFractionalSeconds = ISO8601DateFormatter()
    withoutFractionalSeconds.formatOptions = [.withInternetDateTime]
    return withoutFractionalSeconds.date(from: iso)
  }

  private static func normalizedFractionalSeconds(_ iso: String) -> String {
    guard let dotIndex = iso.firstIndex(of: ".") else { return iso }
    let afterDot = iso.index(after: dotIndex)
    var digitsEnd = afterDot
    while digitsEnd < iso.endIndex, iso[digitsEnd].isNumber {
      digitsEnd = iso.index(after: digitsEnd)
    }
    let digitCount = iso.distance(from: afterDot, to: digitsEnd)
    guard digitCount > 3 else { return iso }
    let head: String = String(iso[..<afterDot])
    let millis: String = String(iso[afterDot..<digitsEnd].prefix(3))
    let tail: String = String(iso[digitsEnd...])
    return head + millis + tail
  }

  public static func relative(
    from iso: String, now: Date = Date(), timeZone: TimeZone = .current
  ) -> String? {
    guard let date = parse(iso) else { return nil }
    let seconds = max(0, Int((now.timeIntervalSince(date)).rounded()))
    if seconds < 45 { return Vocabulary.commonTimeJustNow }
    if seconds < 90 { return Vocabulary.commonTimeMinutesAgo(minutes: 1) }
    let minutes = Int((Double(seconds) / 60).rounded())
    if minutes < 45 { return Vocabulary.commonTimeMinutesAgo(minutes: minutes) }
    if minutes < 90 { return Vocabulary.commonTimeHoursAgo(hours: 1) }
    let hours = Int((Double(minutes) / 60).rounded())
    if hours < 24 { return Vocabulary.commonTimeHoursAgo(hours: hours) }
    let days = Int((Double(hours) / 24).rounded())
    if days < 7 { return Vocabulary.commonTimeDaysAgo(days: days) }
    return absoluteDate(from: iso, timeZone: timeZone)
  }

  public static func absolute(from iso: String, timeZone: TimeZone = .current) -> String? {
    guard let date = parse(iso) else { return nil }
    return dateTimeFormatter(timeZone: timeZone).string(from: date)
  }

  private static func absoluteDate(from iso: String, timeZone: TimeZone = .current) -> String? {
    guard let date = parse(iso) else { return nil }
    return dateFormatter(timeZone: timeZone).string(from: date)
  }

  public static func timestamp(
    from iso: String, now: Date = Date(), timeZone: TimeZone = .current, locale: Locale = .current
  ) -> String? {
    guard let date = parse(iso) else { return nil }
    if now.timeIntervalSince(date) < 7 * 24 * 3600 {
      return relative(from: iso, now: now, timeZone: timeZone)
    }
    return localizedFormatter(timeZone: timeZone, locale: locale).string(from: date)
  }

  public static func exactTooltip(
    from iso: String, timeZone: TimeZone = .current, locale: Locale = .current
  ) -> String? {
    guard let date = parse(iso) else { return nil }
    let local = localizedFormatter(timeZone: timeZone, locale: locale, seconds: true).string(from: date)
    let utc = localizedFormatter(
      timeZone: TimeZone(identifier: "UTC") ?? timeZone, locale: locale, seconds: true
    ).string(from: date)
    return Vocabulary.commonTimeExact(local: local, utc: utc)
  }

  private static func localizedFormatter(
    timeZone: TimeZone, locale: Locale, seconds: Bool = false
  ) -> DateFormatter {
    let formatter = DateFormatter()
    formatter.locale = locale
    formatter.timeZone = timeZone
    formatter.dateStyle = .medium
    formatter.timeStyle = seconds ? .medium : .short
    return formatter
  }

  private static func dateTimeFormatter(timeZone: TimeZone) -> DateFormatter {
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = timeZone
    formatter.dateFormat = "yyyy-MM-dd HH:mm"
    return formatter
  }

  private static func dateFormatter(timeZone: TimeZone) -> DateFormatter {
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = timeZone
    formatter.dateFormat = "yyyy-MM-dd"
    return formatter
  }
}

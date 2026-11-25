import SwiftUI

enum ServerText {
  static let updating = "\(PhoneText.brand) is updating. This usually takes about a minute."
  static let maybe = "\(PhoneText.brand) may be restarting. This usually takes about a minute."
  static let slow = "\(PhoneText.brand) is taking longer than usual."
  static let saved = "Until it is back you see what is saved on this phone."

  static func text(_ outage: ServerOutage) -> String {
    switch outage.kind {
    case .slow: slow
    case .updating: updating
    case .maybe: maybe
    }
  }

  static func savedNotice(_ outage: ServerOutage) -> String { "\(text(outage)) \(saved)" }

  static let readerAway = "\(PhoneText.brand) may be restarting. Try again in about a minute."

  static func isCalm(_ message: String?) -> Bool { message == readerAway || isAway(message) }

  private static func isAway(_ message: String?) -> Bool { message == updating || message == maybe }

  static func showsCalm(_ message: String, outage: ServerOutage?) -> Bool {
    isCalm(message) || (outage != nil && message == APIError.transport("").userMessage)
  }

  static func triesByItself(_ message: String, outage: ServerOutage?) -> Bool { outage == nil && isAway(message) }
}

private struct ServerNote: View {
  let outage: ServerOutage?
  let message: String
  let checking: Bool
  let alignment: HorizontalAlignment
  let retry: () -> Void

  var body: some View {
    let text = outage.map(ServerText.text) ?? message
    let asks = outage?.slow ?? !ServerText.triesByItself(message, outage: nil)
    Group {
      if alignment == .center {
        VStack(spacing: 12) { content(text, asks: asks) }
      } else if !asks {
        HStack(spacing: 10) { content(text, asks: asks) }
      } else {
        ViewThatFits(in: .horizontal) {
          HStack(spacing: 10) { content(text, asks: asks) }
          VStack(alignment: .leading, spacing: 6) { content(text, asks: asks) }
        }
      }
    }
    .accessibilityElement(children: .contain)
  }

  @ViewBuilder
  private func content(_ text: String, asks: Bool) -> some View {
    if !asks || checking {
      ProgressView().controlSize(alignment == .center ? .regular : .small).accessibilityHidden(true)
    }
    Text(text)
      .font(alignment == .center ? .subheadline : .footnote)
      .foregroundStyle(Paper.textSecondary)
      .multilineTextAlignment(alignment == .center ? .center : .leading)
      .fixedSize(horizontal: false, vertical: true)
      .frame(maxWidth: .infinity, alignment: alignment == .center ? .center : .leading)
    if asks {
      Button(PhoneText.tryAgain, action: retry)
        .buttonStyle(.bordered)
        .tint(Paper.action)
        .font(alignment == .center ? .body : .footnote.weight(.semibold))
        .disabled(checking)
    }
  }
}

struct LoadFailure: View {
  @Environment(AppModel.self) private var app
  let message: String
  var prefix: String? = PhoneText.loadFailed
  var own: ServerOutage?
  let retry: () -> Void

  var body: some View {
    let origin = app.session?.origin
    let outage = own ?? app.servers.outage(origin)
    if ServerText.showsCalm(message, outage: outage) {
      ServerNote(
        outage: outage, message: message, checking: own == nil && app.servers.checking.contains(origin ?? ""), alignment: .center
      ) {
        if own == nil, let origin, outage != nil { app.servers.tryAgain(origin) } else { retry() }
      }
      .padding(24)
      .frame(maxWidth: .infinity)
      .task(id: ServerText.triesByItself(message, outage: outage)) {
        guard ServerText.triesByItself(message, outage: outage) else { return }
        try? await Task.sleep(for: .seconds(1))
        if !Task.isCancelled { retry() }
      }
    } else {
      ListMessage(
        title: nil, message: [prefix, message].compactMap { $0 }.joined(separator: " "), tone: Paper.dangerInk,
        actionTitle: PhoneText.tryAgain, action: retry)
    }
  }
}

private struct ServerBanner: ViewModifier {
  @Environment(AppModel.self) private var app
  let shown: Bool

  func body(content: Content) -> some View {
    content.safeAreaInset(edge: .bottom, spacing: 0) {
      if shown, let origin = app.session?.origin, let outage = app.servers.outage(origin) {
        ServerNote(
          outage: outage, message: "", checking: app.servers.checking.contains(origin), alignment: .leading
        ) { app.servers.tryAgain(origin) }
        .padding(.horizontal, 14)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(Paper.surfaceSunken, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
        .padding(.horizontal, 16)
        .padding(.bottom, 8)
      }
    }
  }
}

private struct ServerReturn: ViewModifier {
  @Environment(AppModel.self) private var app
  let visible: Bool
  let refresh: () -> Void
  @State private var handled: Int?

  private struct Key: Equatable {
    let returns: Int
    let visible: Bool
  }

  func body(content: Content) -> some View {
    let returns = app.session.map { app.servers.returns($0.origin) } ?? 0
    content.onChange(of: Key(returns: returns, visible: visible), initial: true) { _, key in
      guard let known = handled else {
        handled = key.returns
        return
      }
      guard key.visible, key.returns != known else { return }
      handled = key.returns
      refresh()
    }
  }
}

extension View {
  func serverBanner(shown: Bool = true) -> some View { modifier(ServerBanner(shown: shown)) }

  func onServerReturn(visible: Bool = true, _ refresh: @escaping () -> Void) -> some View {
    modifier(ServerReturn(visible: visible, refresh: refresh))
  }
}

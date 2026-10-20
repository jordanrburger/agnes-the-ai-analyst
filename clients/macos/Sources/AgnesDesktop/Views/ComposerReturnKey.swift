import AgnesCore
import AppKit
import SwiftUI

enum ComposerReturnKey {
  enum Action: Equatable {
    case send
    case newline
    case passThrough
  }

  static func action(modifiers: EventModifiers, isComposing: Bool) -> Action {
    if isComposing { return .passThrough }
    if modifiers.contains(.shift) || modifiers.contains(.option) { return .newline }
    return .send
  }

  @MainActor
  static var activeEditor: NSTextView? {
    NSApp.keyWindow?.firstResponder as? NSTextView
  }

  @MainActor
  static var isComposing: Bool {
    activeEditor?.hasMarkedText() == true
  }

  @MainActor
  static func handle(_ press: KeyPress, send: @escaping @MainActor () -> Void) -> KeyPress.Result {
    switch action(modifiers: press.modifiers, isComposing: isComposing) {
    case .passThrough:
      return .ignored
    case .newline:
      guard let editor = activeEditor else { return .ignored }
      editor.insertNewlineIgnoringFieldEditor(nil)
      return .handled
    case .send:
      send()
      return .handled
    }
  }
}

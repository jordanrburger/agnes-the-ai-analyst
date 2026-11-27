import AgnesCore
import SwiftUI

struct CoverImageView: View {
  let path: String?
  let client: AgnesRESTClient?
  var isSpace = false
  var onRESTError: ((Error, String) -> Void)?

  @State private var image: CGImage?
  @State private var loadedKey: String?

  private var key: String? {
    guard let path, let client else { return nil }
    return CoverStore.key(account: client.account, path: path)
  }

  var body: some View {
    Color.clear
      .overlay { placeholder }
      .overlay(alignment: .top) {
        if let image, loadedKey == key {
          Image(decorative: image, scale: 1)
            .resizable()
            .aspectRatio(contentMode: .fill)
            .transition(.opacity)
        }
      }
      .clipped()
      .contentShape(Rectangle())
    .task(id: key) {
      guard let key, let path, let client else {
        image = nil
        return
      }
      if loadedKey != key { image = nil }
      do {
        let found = try await CoverStore.shared.image(path: path, client: client)
        guard !Task.isCancelled, self.key == key else { return }
        image = found
        loadedKey = key
      } catch {
        guard !Task.isCancelled, !(error is CancellationError) else { return }
        onRESTError?(error, client.account.profile)
      }
    }
  }

  private var placeholder: some View {
    ZStack {
      AgnesTheme.surfaceSunken
      Image(systemName: isSpace ? "square.grid.2x2" : RailLayout.artifactsSymbol)
        .font(.system(size: 22, weight: .light))
        .foregroundStyle(AgnesTheme.textMuted.opacity(0.6))
    }
    .accessibilityHidden(true)
  }
}

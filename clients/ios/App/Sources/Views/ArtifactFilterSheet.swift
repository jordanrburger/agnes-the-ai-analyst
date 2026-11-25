import SwiftUI

struct ArtifactFilterSheet: View {
  @Environment(\.dismiss) private var dismiss
  @Environment(\.dynamicTypeSize) private var typeSize
  @Binding var filters: ArtifactFilters
  let query: ArtifactQuery
  let backend: (any ArtifactsBackend)?
  let counts: Bool
  let onUnauthorized: () -> Void
  let onShow: () -> Void
  @State private var facets: ArtifactFacets?
  @State private var counted: ArtifactQuery?
  @State private var failure: String?
  @State private var attempt = 0

  private var draft: ArtifactQuery {
    var draft = query
    draft.filters = filters
    return draft
  }

  private var kinds: [ArtifactFilterKind] {
    ArtifactFilterKind.allCases.filter { kind in
      switch kind {
      case .space, .label: filters[kind] != nil || facets?.offers(kind) ?? true
      default: true
      }
    }
  }

  private var showTitle: String {
    ArtifactFacets.showTitle(counts ? facets : nil, of: counted, draft: draft)
  }

  var body: some View {
    NavigationStack {
      List {
        Section {
          ForEach(kinds) { kind in
            NavigationLink(value: kind) {
              ViewThatFits(in: .horizontal) {
                HStack {
                  Text(kind.title).foregroundStyle(Paper.text)
                  Spacer(minLength: 12)
                  value(kind)
                }
                VStack(alignment: .leading, spacing: 2) {
                  Text(kind.title).foregroundStyle(Paper.text)
                  value(kind)
                }
              }
              .accessibilityElement(children: .combine)
            }
            .listRowBackground(Paper.surface)
          }
        }
        if let failure {
          ListNote(text: "\(PhoneText.loadFailed) \(failure)", actionTitle: PhoneText.tryAgain) { attempt += 1 }
        }
      }
      .scrollContentBackground(.hidden)
      .background(Paper.canvas)
      .navigationTitle(PhoneText.filters)
      .navigationBarTitleDisplayMode(.inline)
      .navigationDestination(for: ArtifactFilterKind.self) { kind in
        FilterChoices(
          kind: kind, chosen: filters[kind], query: draft, backend: backend, counts: counts,
          onUnauthorized: onUnauthorized
        ) { filters[kind] = $0 }
      }
      .toolbar {
        ToolbarItem(placement: .cancellationAction) { Button(PhoneText.cancel) { dismiss() } }
        ToolbarItem(placement: .primaryAction) {
          Button(PhoneText.resetFilters) { filters = ArtifactFilters() }.disabled(filters.isEmpty)
        }
      }
      .safeAreaInset(edge: .bottom) {
        Button(action: onShow) {
          Text(showTitle).font(.headline).frame(maxWidth: .infinity).padding(.vertical, 6)
        }
        .buttonStyle(.borderedProminent)
        .tint(Paper.actionFill)
        .foregroundStyle(Paper.actionInk)
        .padding(.horizontal, 20)
        .padding(.vertical, 8)
        .background(Paper.canvas)
      }
    }
    .tint(Paper.action)
    .presentationDetents(typeSize.isAccessibilitySize ? [.large] : [.medium, .large])
    .presentationDragIndicator(.visible)
    .task(id: FacetKey(query: draft, attempt: attempt)) { await load() }
  }

  private func value(_ kind: ArtifactFilterKind) -> some View {
    Text(filters[kind]?.title ?? PhoneText.filterAny)
      .foregroundStyle(filters[kind] == nil ? Paper.textMuted : Paper.action)
      .lineLimit(2)
  }

  private func load() async {
    guard let backend else { return }
    let asked = draft
    do {
      let found = try await backend.artifactFacets(asked)
      guard !Task.isCancelled else { return }
      facets = found
      counted = asked
      failure = nil
    } catch APIError.unauthorized {
      onUnauthorized()
    } catch {
      guard !Task.isCancelled else { return }
      failure = (error as? APIError ?? .transport("")).userMessage
    }
  }
}

private struct FacetKey: Equatable {
  let query: ArtifactQuery
  let attempt: Int
}

private struct FilterChoices: View {
  @Environment(\.dismiss) private var dismiss
  let kind: ArtifactFilterKind
  let chosen: FilterValue?
  let query: ArtifactQuery
  let backend: (any ArtifactsBackend)?
  let counts: Bool
  let onUnauthorized: () -> Void
  let choose: (FilterValue?) -> Void
  @State private var choices: [FacetChoice]?
  @State private var failure: String?
  @State private var name = ""
  @State private var attempt = 0

  private var shown: [FacetChoice] {
    var all = choices ?? []
    if let chosen, !all.contains(where: { $0.value.id == chosen.id }) {
      all.insert(FacetChoice(value: chosen, count: nil), at: 0)
    }
    let term = name.trimmingCharacters(in: .whitespacesAndNewlines)
    return term.isEmpty ? all : all.filter { $0.value.title.localizedStandardContains(term) }
  }

  var body: some View {
    List {
      if name.isEmpty { row(nil, title: PhoneText.filterAny, count: nil) }
      ForEach(shown) { choice in row(choice.value, title: choice.value.title, count: counts ? choice.count : nil) }
      if let failure {
        ListNote(text: "\(PhoneText.loadFailed) \(failure)", actionTitle: PhoneText.tryAgain) { attempt += 1 }
      } else if choices == nil {
        ProgressView().frame(maxWidth: .infinity).listRowBackground(Color.clear)
      } else if shown.isEmpty {
        ListMessage(title: nil, message: PhoneText.noFacetValues).listRowBackground(Color.clear)
      }
    }
    .scrollContentBackground(.hidden)
    .background(Paper.canvas)
    .navigationTitle(kind.title)
    .navigationBarTitleDisplayMode(.inline)
    .modifier(ChoiceSearch(name: $name, offered: kind != .status && kind != .data))
    .task(id: attempt) { await load() }
  }

  private func row(_ value: FilterValue?, title: String, count: Int?) -> some View {
    Button {
      choose(value)
      dismiss()
    } label: {
      HStack(alignment: .firstTextBaseline, spacing: 12) {
        Text(title).foregroundStyle(Paper.text).frame(maxWidth: .infinity, alignment: .leading)
        if let count { Text(verbatim: String(count)).foregroundStyle(Paper.textMuted) }
        if value?.id == chosen?.id {
          Image(systemName: "checkmark").foregroundStyle(Paper.action).accessibilityHidden(true)
        }
      }
      .contentShape(Rectangle())
    }
    .buttonStyle(.plain)
    .listRowBackground(Paper.surface)
    .accessibilityAddTraits(value?.id == chosen?.id ? .isSelected : [])
  }

  private func load() async {
    guard let backend else { return }
    var asked = query
    asked.filters = query.filters.without(kind)
    do {
      let found = try await backend.artifactFacets(asked)
      guard !Task.isCancelled else { return }
      choices = found.choices(kind)
      failure = nil
    } catch APIError.unauthorized {
      onUnauthorized()
    } catch {
      guard !Task.isCancelled else { return }
      failure = (error as? APIError ?? .transport("")).userMessage
    }
  }
}

private struct ChoiceSearch: ViewModifier {
  @Binding var name: String
  let offered: Bool

  func body(content: Content) -> some View {
    if offered {
      content.searchable(text: $name, placement: .navigationBarDrawer(displayMode: .always))
    } else {
      content
    }
  }
}

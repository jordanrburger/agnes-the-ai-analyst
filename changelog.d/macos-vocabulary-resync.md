### Internal
- The macOS desktop client's generated `Vocabulary.swift` is regenerated from the shared catalog again, and the macOS CI job now also runs when `clients/shared/vocabulary.json` changes, so a catalog edit can no longer land with a stale generated file.

### Fixed
- **The macOS app build in the release workflow succeeds again.** The universal (Apple Silicon + Intel) build now compiles each architecture separately and joins them with `lipo`, because building both at once failed on the CI's Xcode; the desktop pull-request check now builds the same universal bundle, so a packaging break shows up before merge.

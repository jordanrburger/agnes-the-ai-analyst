### Added
- **Download the Agnes app for macOS from your own instance.** With the new
  `desktop_app_download` switch on (off by default; `/admin/server-config` →
  `features`), signed-in people get a **macOS app** block on
  `/how-it-works#cli` with the version, size, SHA-256 and a Download button,
  plus `agnes desktop download [--to PATH] [--json]`, which checks the
  checksum and size before it saves the file and keeps any earlier copy when
  a download fails. The app is a universal build (Apple Silicon and Intel,
  macOS 14 or later) built from the same release as the server and shipped
  inside its image, so on-prem instances get it too. It is not Developer ID
  signed or notarized: the first launch is allowed once in System Settings →
  Privacy & Security. API: `GET /api/desktop/macos/latest` and the
  digest-qualified `GET /desktop/macos/{sha256}/Agnes-<version>-macOS.zip`;
  see the new user guide page *The Agnes app for macOS*.

### Internal
- Official image builds (`release.yml` on `main`, version tags and manual
  runs; every `image-rich.yml` run) now build the universal macOS app on a
  `macos-15` runner through the reusable `macos-app.yml` workflow and refuse
  to publish when it fails; feature-branch images, local builds and a rich
  image of a ref that predates the packaging script carry no app. The image build now uses the checked-out workspace as its Docker
  context (`context: .`) instead of the Git context, which also makes
  `image-rich.yml` build the ref it was asked for.

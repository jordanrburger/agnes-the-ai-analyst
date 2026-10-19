### Fixed

- **The macOS app downloaded from an instance no longer crashes on launch.** The release build looked for its images next to the app and in the build machine's folders instead of inside the app, so it quit as soon as the sidebar appeared.

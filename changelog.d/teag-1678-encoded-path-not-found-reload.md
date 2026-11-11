### Fixed
- **A signed-in browser no longer reloads in a loop on a path with an encoded slash or backslash.** A path such as `/%2F%2Fevil.example.com`, `/%5Cevil.example.com`, `/a%25b` or one with an invalid UTF-8 escape now shows the "This page doesn't exist" page once instead of reloading about once a second.

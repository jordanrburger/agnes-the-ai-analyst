### Fixed
- **The Collections embedding job no longer times out on instances with many embedded chunks.** Since 2026.49.0 every run checked the length of each stored chunk vector, which took about 20 seconds on a large corpus and failed every run. It now looks only for chunks without a vector, as before 2026.49, and checks vector lengths only while the built-in embedding model is changing.

### Fixed
- **What's new no longer links to pages that answer 404.** A release note that
  links a documentation page whose feature is off on this instance (for example
  `/documentation/agent-topics`) now shows the link text without the link, and
  the link comes back as soon as the feature is turned on. The Agnes features
  pages (`/features/...`) treat their "User guide" links the same way. Links to
  repository files (`docs/RBAC.md`, `LICENSE`, ...) and the placeholder `(url)`
  in older notes render as plain text. In `GET /api/whats-new` only
  `headline_html` and `detail_html` change; the `headline` and `detail`
  markdown that `agnes changelog` prints is unchanged. A new fragment that
  links a repository path now fails `tests/test_changelog_integrity.py`.

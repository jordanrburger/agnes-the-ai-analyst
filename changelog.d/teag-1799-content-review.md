### Added
- **Content review: see what to clean up and move many artifacts to the trash at once.** With the
  `better_search` switch on, `agnes artifact review`, the `artifact_review` MCP tool and
  `GET /api/artifacts/review` list every artifact you can open with its age (source date for an
  untouched import, the latest home or Page publish for one made here), origin, owner and whether
  that account is active, readable Spaces, links from other artifacts' main documents, related
  links, opens in 180 days where you may see them and namesakes, filtered by origin, Space,
  inactive owner, age, link count or title, with a summary over every match.
  `agnes artifact review-trash IDS... [--dry-run]`, `artifact_review_trash` and
  `POST /api/artifacts/review/trash` move up to 100 at once, each checked on its own, with a dry
  run that names the artifacts linking to each one. See
  [Review artifacts for clean-up](/documentation/artifact-content-review).

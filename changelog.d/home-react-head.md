### Internal

- `/home` has a React version built behind the scenes; people still see the current page until it is switched over. Its data comes from the new `GET /api/home` (setup state, agent tiles, example prompts, setup script, the operator overview and the news intro as sanitized HTML), and `GET /api/me/home-stats` and `POST /api/me/onboarded` now declare their response shapes.

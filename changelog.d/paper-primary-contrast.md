### Changed

- The paper theme's primary colour is one shade darker (sky-700 `#0369a1`, was sky-600 `#0284c7`), so white text on primary buttons and primary-coloured links meet WCAG AA contrast (5.9:1 on white, was 4.1:1; about 5.5:1 as link text on the paper page background). Hover moves to sky-800 `#075985`. The bundled default brand follows the same token, so the React pages and the classic pages change together; an instance with its own brand file keeps its colours.

### Fixed

- After a deploy, the artifact review page, reader menu and the other Agnes-owned scripts on the artifacts host take effect on the next page load instead of up to a day later. These files are now revalidated on every load and answered with `304 Not Modified` while they are unchanged. Vendored libraries keep their day-long cache.

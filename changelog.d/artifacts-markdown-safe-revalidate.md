### Fixed

- The shared Markdown sanitizer that renders artifact review comments is revalidated on every load, like the other Agnes-owned scripts on the artifacts host, so a deploy that changes it takes effect on the next page load instead of up to a day later. Only third-party vendored libraries keep the day-long cache.

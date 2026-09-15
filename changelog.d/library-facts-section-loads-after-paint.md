### Fixed

- The Library collection page no longer waits on the fact graph to render. Deriving the Facts section was 4.9 s of a 6.2 s render on a 292k-file / 805k-fact collection; the page now paints without it and fetches it from `GET /library/{slug}/facts` afterwards, the same lazy shape a folder's file rows already use. A collection with no readable facts still renders no Facts section at all.
- `GET /library/{slug}` ran on the event loop despite having no `await` in it, so one slow render blocked every other request in the process — six concurrent loads of a large collection took 35 s each while six loads of a small one stayed under 0.7 s. It is a plain `def` now, dispatched to the thread pool, and pinned by `tests/test_event_loop_offload_guard.py` so it cannot drift back.
- **One cold Facts section costs one query, not one per open tab.** Deferring
  the section means every page load requests it separately, and concurrent
  requests sharing a cache key all missed together and all ran the same
  multi-second graph query, each on its own pooled connection. The first
  caller now computes while the rest wait on it and reuse the result; a
  failure wakes them without being cached, and a peer that waits too long
  computes for itself rather than hanging. Cache entries are also timestamped
  on completion instead of on entry, so a slow query no longer stores a
  result that is already most of its TTL old.
- **The Facts section has a usable page for readers without JavaScript.** The
  `<noscript>` link opened the fragment URL directly, which answered with a
  bare, unstyled partial. That URL now serves the fragment inside the page
  shell — with the Facts styles, which moved to a partial both renderers
  include — when it is reached as a navigation rather than a `fetch`.

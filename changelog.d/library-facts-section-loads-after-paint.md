### Fixed

- The Library collection page no longer waits on the fact graph to render. Deriving the Facts section was 4.9 s of a 6.2 s render on a 292k-file / 805k-fact collection; the page now paints without it and fetches it from `GET /library/{slug}/facts` afterwards, the same lazy shape a folder's file rows already use. A collection with no readable facts still renders no Facts section at all.
- `GET /library/{slug}` ran on the event loop despite having no `await` in it, so one slow render blocked every other request in the process — six concurrent loads of a large collection took 35 s each while six loads of a small one stayed under 0.7 s. It is a plain `def` now, dispatched to the thread pool, and pinned by `tests/test_event_loop_offload_guard.py` so it cannot drift back.

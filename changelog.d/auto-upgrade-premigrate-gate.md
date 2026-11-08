### Fixed
- **An instance whose new image fails its database migration keeps serving
  the previous image.** The auto-upgrade tick now applies the new image's
  migrations in a one-off container before it recreates anything; when they
  fail it leaves the running stack alone, alerts once, and waits for the next
  image instead of taking the instance down.

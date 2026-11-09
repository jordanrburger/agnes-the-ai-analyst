### Fixed
- **Deleting a collection while its files are still processing no longer leaves its tables
  behind.** A file that finishes after the delete is refused instead of writing its table into
  the deleted collection, where every later rebuild kept attaching it.

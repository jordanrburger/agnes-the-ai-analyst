### Fixed
- **Deleting a collection while its files are still processing no longer leaves its tables
  behind.** Each such file is either refused or has its table removed by the delete. Before,
  the file wrote its table into the deleted collection, and every later rebuild kept attaching
  it.

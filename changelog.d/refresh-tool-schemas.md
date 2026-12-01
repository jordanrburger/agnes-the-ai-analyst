### Changed
- **Reports that fetch each reader's numbers from a connected system open faster.** Within one refresh for one
  reader, Agnes asks the connected system for its list of tools and their result formats once per reader and
  sign-in, for at most 10 minutes, instead of once per new connection. Every result is still checked against its
  format, and nothing changes outside a reader's refresh.

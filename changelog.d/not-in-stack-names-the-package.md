### Changed
- **"Not in your stack" now says which package to add when you already have
  access to it.** On an instance in the "subscribe to add" stack mode, a query,
  schema or sample request for a table that sits in a Data Package granted to
  one of your groups, but not yet added to your stack, used to answer only
  "ask an admin". It now names that package and the command to add it
  (`agnes stack add data_package <id>`, then `agnes catalog --refresh`). A
  package you are not granted is never named.

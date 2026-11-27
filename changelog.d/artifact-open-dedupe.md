### Changed
- **Opening an artifact sends fewer duplicate requests.** The viewer loads its comments and its page list once per open instead of fetching the same lists twice, and the comments panel waits for the page list rather than loading the comments a second time once it arrives.

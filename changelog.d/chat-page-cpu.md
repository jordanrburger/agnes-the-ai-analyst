### Changed

- The embedded agent chat page and the agents list load faster: each request does less repeated work on the server (shared reads within a request, cached state paths and configuration lookups), so opening an agent by link is quicker when several requests arrive together. Output is unchanged.

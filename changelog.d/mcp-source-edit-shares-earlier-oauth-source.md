### Fixed
- **An MCP source that signs people in through OAuth and was registered
  before Member Access existed can now get Member Access from its edit page.**
  Its Access section listed the Everyone group it was granted at registration,
  but Save stayed disabled with "Nothing to save yet", so members never saw the
  source under My connections and its tools were never discovered. The section
  now says Member Access is off, and Save turns it on for the groups shown; the
  first person to connect finds its tools, as for a newly registered source.

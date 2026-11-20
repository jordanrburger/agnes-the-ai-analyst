### Changed
- **A workflow that reads content from outside needs a person to approve its outside writes.** Not only web pages
  and a connection's tools now. These make every step that writes outside the workflow need `approval: person`
  (`outside_write_needs_person`):
  - reading Linear issues or comments, or email replies;
  - a phone call's result;
  - using the input of a run started by a webhook or a Jira event.

  An agent's approval used to be enough. Anyone outside can write that content, and it could tell an agent what to
  do; the error now says so. The Linear watch and campaign examples and the support escalation template now name a
  person to approve their posts.

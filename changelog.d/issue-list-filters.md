### Added
- **Filter and order the issue report lists.** My reports, Assigned to my teams, Shared with me and Admin › Issue reports now have one Filter menu (status, team with Waiting for triage and No team, category, reporter, Parked, created) with the number of reports each choice leaves, and Display orders by last activity or by creation; the address keeps both. Status is a filter now, open reports by default, and `?status=resolved` and `?status=all` links still work. The four list endpoints take `team`, `category`, `reporter`, `parked`, `created`, `order` and `facets=true`; callers that send none of them get the same answer as before, and `team` is ignored on a reporter's own and shared lists and while triage is off.

### Changed
- **A list that the server filters counts what the server counts.** An `IndexPage` list with a server search and a server total no longer filters its loaded page in the browser, so its count reads the server total instead of "200+" or "200 of 230".
- **An on/off choice in a Filter menu shows its count.** When the menu shows how many records each choice leaves, an on/off choice such as Parked now shows its number too.

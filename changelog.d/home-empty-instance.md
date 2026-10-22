### Fixed
- **Home no longer shows a red "Your numbers could not be loaded." box when
  Artifacts is switched off.** The SPA bootstrap for `/dashboard` now carries a
  `home` block (`artifacts`, `agents`) and Home leaves out Your numbers, Recent
  artifacts, Pin a number and the Numbers first layout when Artifacts is off,
  without calling the artifact endpoints. A `404 artifacts_disabled` answer
  reads as nothing to show. A pins failure no longer refetches in a loop.
- **Home section failures are calm.** Numbers, New for you, Recent artifacts,
  Today and Needs you show a quiet "didn't load" line with Retry
  (`SectionFailed` pattern) instead of a red box.
- **Today shows Connect Google Calendar only when the calendar is offered** on
  the instance (or the person turned meetings on themselves).

### Added
- **Start here on a quiet Home.** When at most one section has anything in it,
  Home replaces the stack of one-line empty sections with one centred Start here
  area: up to four real next steps for this person (Ask about your data, Connect
  Google Calendar, Set up an agent, Pin a number, Connect Linear), each shown only
  when it is available. A customized layout keeps its sections. New `StartHere`
  pattern.

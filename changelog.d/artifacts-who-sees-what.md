### Added
- **An artifact's detail page now says in one card who can open it and whose
  access fetches its numbers.** "Who sees what" names the reach (anyone with
  the link, everyone signed in, only the named groups, or only the owner) and
  who owns and manages it; the live-data line names the technical account the
  numbers are fetched as and the groups it may serve, or says each reader
  sees their own. A check turns red when the sharing reaches a group the
  account may not serve (the numbers are then blocked for every reader) and
  amber when anonymous readers of a public link will never see live numbers.
  Each line links to the control that changes it. The Data panel also says
  that the numbers are fetched with the account's access, not the owner's
  or the reader's.

### Changed
- **Passwords protect public links only.** Setting a password on a
  signed-in-only artifact is refused with `409 password_requires_public_link`
  — sharing already decides who may open it — and "Set password" is offered
  only on a public artifact. A password stored while the link was public is
  kept but has no effect after a switch to signed-in only, and applies again
  on a switch back; the detail page says so. Owners, managers and Admins still
  skip the password on their own link, and the page now shows them a badge
  saying so, so testing your own link no longer looks like the password is
  not working.

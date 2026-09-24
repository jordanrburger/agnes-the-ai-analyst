### Changed

- Admin onboarding and member onboarding are now separate experiences rather
  than the member one plus an extra card. The sidebar carries whichever job is
  yours: an admin whose instance still needs setting up sees "Finish setup" and
  how many steps are left — in the collapsed sidebar too, as a small numeral
  beside the icon; everyone else sees the "Getting started" checklist.
  When setup completes the slot hands over to Getting started, which is the
  honest order — the checklist opens with "ask your first question", and on an
  instance with nothing connected that is advice that cannot succeed.
- The admin setup chain is no longer a progress card in the sidebar. `/admin`
  already shows it in full, with each step's state, its link, and what it
  unblocks; the sidebar carries the prompt and the destination carries the work.
- The "Getting started" checklist opens beside the sidebar rather than inside
  it, the same way the Help menu one row above already did. Expanding it in the
  column cost a third of the conversation list and clipped the list's own
  dismiss control below a scroll line. The collapsed rail has always opened it
  this way — now both do.
- The analyst onboarding card is called "Getting started" wherever it appears.
  It had three titles across two surfaces for one list.

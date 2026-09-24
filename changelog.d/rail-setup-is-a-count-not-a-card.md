### Changed

- Admin onboarding and member onboarding are now separate experiences rather
  than the member one plus an extra card. The sidebar carries whichever job is
  yours: an admin whose instance still needs setting up sees "Finish setup" and
  how many steps are left — in the collapsed sidebar too, as a small numeral
  beside the icon; everyone else sees the "Getting started" checklist.
  When setup completes the slot hands over to Getting started, which is the
  honest order — the checklist opens with "ask your first question", and on an
  instance with nothing connected that is advice that cannot succeed.
- The admin setup chain opens beside the sidebar, like Getting started. "Finish
  setup" lists every step with its state, each leading to the admin page that
  does it, and one link to the whole chain on `/admin` — so looking at what is
  left no longer moves you off the page you were on. The old card's "Skip
  setup" and its "Show setup checklist" undo are gone: the card leaves on its
  own when setup completes.
- The "Getting started" checklist opens beside the sidebar rather than inside
  it, the same way the Help menu one row above already did. Expanding it in the
  column cost a third of the conversation list and clipped the list's own
  dismiss control below a scroll line. The collapsed rail has always opened it
  this way — now both do.
- The analyst onboarding card is called "Getting started" wherever it appears.
  It had three titles across two surfaces for one list.

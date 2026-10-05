### Fixed
- **Keyboard and screen-reader access to the page chrome (WCAG 2.1 AA).** Every
  page now opens with a "Skip to main content" link as its first tab stop, so a
  keyboard user no longer tabs through the whole rail first. The onboarding
  tour card is a named dialog that takes focus when it opens, keeps Tab inside
  it (the step that asks you to type in the composer keeps the composer
  reachable), closes on Escape and gives focus back to where you were; its
  progress dots no longer carry a disallowed `aria-label`. "Keep a local copy"
  and every other primary button show a focus ring. The Sign In / Sign Up
  switch on `/login/password` is a tablist with Left and Right arrow-key
  navigation.

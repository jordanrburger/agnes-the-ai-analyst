### Fixed
- **The sign-in page's animation costs much less.** The scrolling showcase, its agent avatars and the animated
  backdrop now move together on one shared clock: the showcase scrolls at 30 frames a second instead of the screen's
  refresh rate, the avatars draw only when they change, and the backdrop redraws about 15 times a second at a capped
  resolution. The showcase's cards no longer blur what is behind them. A hidden tab draws nothing and picks up again
  when shown; reduced motion shows a still frame, as before.

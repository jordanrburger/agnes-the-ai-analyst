### Changed
- **How it works is now part of Home.** Connecting an AI tool and setting up
  the CLI moved to the new **Set up your tools** section on `/home`. Its
  **Connect your AI tool** tab (`/home#connect`) has the connector URL and a
  step-by-step guide per tool; its **Terminal & data agent** tab (`/home#cli`)
  has the login token, the install script, the restricted-machine install and
  the macOS app download. `/how-it-works` redirects to `/home`, keeping the
  `#connect` / `#cli` anchor and a `?tool=` choice. A person who has not
  finished setup lands on `/home#connect` after signing in, and
  `/me/ai-connector` redirects there too. The Help menu's
  **How {brand} works** opens the getting-started guide, and the page's prose
  now lives in the user guide.
- **New `POST /api/me/journey/use-anywhere`.** `/home` calls it to tick the
  "take {brand} to your tools" onboarding step once someone opens the setup.

### Removed
- The per-account tool, passthrough-tool, skill and Cowork plugin-package lists
  that sat under **Advanced & reference** on How it works. A connected
  assistant lists its own tools, skills are in the Library, and each plugin's
  page keeps **Download for Cowork**.

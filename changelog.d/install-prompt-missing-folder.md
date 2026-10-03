### Fixed
- The install prompt (`/llms.txt`) no longer says a missing workspace folder
  is created: `agnes onboard` refuses it, and the document now says so in both
  places. `agnes onboard --json` puts the command to run (`mkdir -p …`) into
  the refusal's `next` field, which used to stop at "for example:".

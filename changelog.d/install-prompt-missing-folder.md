### Fixed
- The install prompt (`/llms.txt`) no longer says a missing workspace folder
  is created: `agnes onboard` refuses it, and the document now says so
  everywhere it mentions the folder. The refusal itself now tells you to create
  the folder and run the same `agnes onboard` command again with the options it
  had (it used to suggest a bare `agnes onboard`, which on a new machine has no
  server to talk to), and `agnes onboard --json` carries that instruction and
  the `mkdir -p …` command in the refusal's `next` field, which used to stop at
  "for example:".

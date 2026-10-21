### Fixed

- An agent run cut short by a server restart now says "Interrupted by a server restart before it finished. Run it again." on the run, in the job API and in the app, instead of "Something went wrong" or "agent turn outcome unknown: the prompt may or may not have run". Its `error_code` stays `outcome_unknown`.

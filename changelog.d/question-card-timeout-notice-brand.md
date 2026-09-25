### Fixed
- **The "no answer provided" timeout notice now uses the instance's own configured product brand, not the literal "Agnes".** A white-labeled instance running under its own product name previously leaked "Agnes" into that notice — server-authored and client-rendered copy both hardcoded the name. Both now resolve the instance's short brand at the time the notice is shown.

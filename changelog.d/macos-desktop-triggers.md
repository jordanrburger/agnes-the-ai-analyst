### Internal
- The macOS desktop workflow no longer runs on backend `app/api` changes (it never started a server, so it could not catch them), runs nightly on `main` instead of on every push to it, and, like the iOS workflow, cancels a pull-request run that a newer push superseded.

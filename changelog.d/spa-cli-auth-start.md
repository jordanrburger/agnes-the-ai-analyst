### Changed

- The page that confirms an `agnes auth login` sign-in (`/cli/auth/start`) is now built in React. A malformed sign-in link shows an error on the page instead of a bare `400`.
- `POST /cli/auth/start` takes a JSON body (`port`, `state`) and returns `{"redirect_url": ...}` for the page to follow, instead of a form post answered with a `303` redirect.

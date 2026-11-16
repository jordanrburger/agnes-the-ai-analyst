### Fixed
- **A hosted data app marked "container not listening" serves again as soon as
  its container answers.** One connection failure past the start window, such
  as a request that arrived while the server was stalled, used to keep the app
  in `error` until someone redeployed it, even though its container was healthy
  the whole time. The next request now retries the container and puts the app
  back to running when it answers. Other errors, such as a failed deploy, still
  need a redeploy.

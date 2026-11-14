### Internal
- A conformance suite drives a neutral fake connector through the Issue Connector API: filing, comments both ways, a
  tracker comment on the feed, an echo, an expired cursor and its resync, a tracker-held resolve and a thread request
  with its pending comments. Driving it showed that a status move on a triaged report fed a `responder.changed` event
  naming the same responder; that event is now written only when the responder differs from the one before (#7448).

### Added
- **The Microsoft Teams bot answers in Teams.** Behind the `teams_bot` switch,
  `POST /api/teams/messages` is the bot's messaging endpoint. It accepts only
  requests signed by the Bot Framework and serves only 1:1 chats, and with a
  single tenant app only people of that tenant. Someone who writes to the bot,
  or adds it, before linking their Teams account gets a one-time link back in
  the chat. The bot does not chat yet. On-prem, the one path must be
  reachable from the internet and the instance must reach
  `login.botframework.com`, `login.microsoftonline.com` and
  `smba.trafficmanager.net`. Guide: `/documentation/admin-teams`.

### Internal
- Behind a load balancer with gateway replicas, route `/api/teams/messages` to
  the gateway (both shipped Caddyfiles do).

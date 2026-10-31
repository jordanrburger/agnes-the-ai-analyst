### Internal
- The wallet model check runs the user-freeze, revoke and merchant-block
  actions on every pull request again, one admin step at a time
  (`WalletPurchase__authority_once.cfg`, 2.9 M states). The full two-step
  config stays on the weekly run; on the pull-request runner it needed about
  620 seconds against the 600-second limit.

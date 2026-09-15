### Added
- **`kai_sandbox_warm_pool` per-VM Terraform field** on the `customer-instance`
  module, so an operator can size the kai-sandbox warm pool the way every other
  per-VM ceiling is set. It writes `KAI_SANDBOX_WARM_POOL` into the instance's
  `.env`, which is the only durable place for it: the startup script rewrites
  that file from scratch on every boot, so a hand-set value silently drops back
  to 0 at the next one. Default 0 (off). Refused at plan time when the VM does
  not run the local sandbox gateway — nothing would read it — and when the
  value is not a whole number of containers between 0 and 64 (the gateway's own
  ceiling; it reads anything outside that range as 0, so an over-large value
  would silently run no pool at all). Like every startup-script-owned value it
  lands on VM recreate.

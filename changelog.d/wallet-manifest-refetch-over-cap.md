### Fixed
- **A Merchant that raised its published maximum is paid right away.** When a
  price is above the maximum the Agent Wallet read from the Merchant's manifest
  earlier (it is kept for a day), the wallet now reads the manifest again
  before refusing `over_purchase_cap`, at most once a minute per Merchant. If
  the fresh manifest allows the price the purchase goes ahead; if it still does
  not, or the manifest cannot be read, the purchase is refused as before. The
  interval is `wallet.manifest_refetch_seconds` in `/admin/server-config`
  (default 60; 0 turns the re-read off).

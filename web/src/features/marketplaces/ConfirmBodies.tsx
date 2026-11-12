import { Checkbox } from '@keboola/design'
import type { Marketplace, Plugin } from './types'

export function DeleteConfirmBody({
  marketplace,
  purge,
  onPurgeChange,
}: {
  marketplace: Marketplace
  purge: boolean
  onPurgeChange: (purge: boolean) => void
}) {
  return (
    <>
      Remove &quot;{marketplace.name || marketplace.id}&quot;? It stops syncing and its plugins drop
      out of the served feed.
      <br />
      <br />
      <Checkbox
        id="confirm-purge"
        checked={purge}
        onCheckedChange={(checked) => onPurgeChange(checked === true)}
      >
        Also delete the working copy from disk
      </Checkbox>
    </>
  )
}

export function PluginToggleConfirmBody({
  plugin,
  revokeGrants,
  onRevokeGrantsChange,
}: {
  plugin: Plugin
  revokeGrants: boolean
  onRevokeGrantsChange: (value: boolean) => void
}) {
  return (
    <>
      <strong>{plugin.name}</strong>
      <br />
      {plugin.admin_disabled ? (
        <>
          This re-enables the plugin instance-wide.
          <br />
          &middot; It returns to the served feed (RBAC) for everyone holding a grant.
          <br />
          &middot; It reappears on the marketplace page, my-stack, and the synthetic served
          marketplace.
          <br />
          &middot; Grants are exactly as they were — disabling never touched them, so nothing has to
          be re-granted.
        </>
      ) : (
        <>
          After confirming, this plugin disappears for <strong>all users</strong> across every
          served surface:
          <br />
          &middot; The served feed (RBAC) no longer includes it.
          <br />
          &middot; It is hidden from the marketplace page.
          <br />
          &middot; It drops out of every user&apos;s my-stack.
          <br />
          &middot; It is removed from the synthetic served marketplace.
          <br />
          <br />
          Grants are left alone, including one that reaches everyone — this hides the plugin, it
          does not un-grant it. Turning it back on restores exactly the reach it had.
          <br />
          <br />
          <Checkbox
            id="disable-revoke-grants"
            checked={revokeGrants}
            onCheckedChange={(checked) => onRevokeGrantsChange(checked === true)}
            description="Permanent retirement: re-enabling later will not bring it back for anyone until groups are re-granted."
          >
            Also revoke all group grants for this plugin
          </Checkbox>
        </>
      )}
    </>
  )
}

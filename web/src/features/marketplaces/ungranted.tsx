import { AppLink } from '../../patterns/AppLink'
import { Note } from '../../patterns'

interface PluginRef {
  name: string
  admin_disabled?: boolean
}

interface GrantRef {
  resource_id: string
}

export function countUngrantedPlugins(
  byMarketplace: ReadonlyArray<{ marketplaceId: string; plugins: readonly PluginRef[] }>,
  grants: readonly GrantRef[],
): number {
  const granted = new Set(grants.map((g) => g.resource_id))
  let count = 0
  for (const { marketplaceId, plugins } of byMarketplace) {
    for (const plugin of plugins) {
      if (plugin.admin_disabled) continue
      if (!granted.has(`${marketplaceId}/${plugin.name}`)) count += 1
    }
  }
  return count
}

export function UngrantedNote({ count }: { count: number }) {
  if (count <= 0) return null
  const one = count === 1
  return (
    <Note
      tone="warn"
      id="mp-ungranted-note"
      action={{
        label: one ? 'Grant it to a group' : 'Grant them to a group',
        href: '/admin/access?kind=marketplace_plugin',
      }}
    >
      <strong>
        {count} plugin{one ? '' : 's'} granted to no group
      </strong>{' '}
      — synced and listed below, but the served marketplace is filtered by group, so{' '}
      {one ? 'it reaches' : 'they reach'} nobody. Grant {one ? 'it' : 'them'} to a group and{' '}
      {one ? 'it appears' : 'they appear'} in those people&rsquo;s Library.{' '}
      <AppLink href="/admin/users">Preview someone&rsquo;s Library</AppLink>
    </Note>
  )
}

import { Switch } from '@keboola/design'
import { useState } from 'react'
import { Note, TagChip } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { AccessApi, AccessOverview, OverviewGrant, OverviewGroup } from './api'
import { orderedGroups } from './groups'
import { groupName } from './model'

export const BUILD_APPS = 'data_app_authoring'

export function offersBuildApps(overview: AccessOverview): boolean {
  return overview.resources.some((resource) => resource.type_key === BUILD_APPS)
}

function buildAppsGrant(overview: AccessOverview, groupId: string): OverviewGrant | undefined {
  return overview.grants.find((g) => g.group_id === groupId && g.resource_type === BUILD_APPS)
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

function useBuildAppsToggle(
  overview: AccessOverview,
  client: AccessApi,
  refresh: () => Promise<unknown>,
) {
  const [busy, setBusy] = useState<string | null>(null)
  const toggle = async (group: OverviewGroup) => {
    const held = buildAppsGrant(overview, group.id)
    const name = groupName(group)
    setBusy(group.id)
    try {
      if (held) await client.revoke(held.id)
      else
        await client.batch([
          { op: 'create', group_id: group.id, resource_type: BUILD_APPS, resource_id: BUILD_APPS },
        ])
      await refresh()
      toast.success(held ? `${name} can no longer build apps` : `${name} can now build apps`)
    } catch (error) {
      toast.error(`Could not change whether ${name} can build apps: ${errorText(error)}`)
    } finally {
      setBusy(null)
    }
  }
  return { busy, toggle, holds: (id: string) => Boolean(buildAppsGrant(overview, id)) }
}

export function BuildAppsSwitch({
  group,
  overview,
  client,
  refresh,
}: {
  group: OverviewGroup
  overview: AccessOverview
  client: AccessApi
  refresh: () => Promise<unknown>
}) {
  const { busy, toggle, holds } = useBuildAppsToggle(overview, client, refresh)
  return (
    <Switch
      checked={holds(group.id)}
      disabled={busy !== null}
      onCheckedChange={() => void toggle(group)}
      description="Create, push and deploy data apps. Opening an app is granted per app."
    >
      Can build apps
    </Switch>
  )
}

export function WhoBuildsApps({
  overview,
  client,
  refresh,
  onClose,
}: {
  overview: AccessOverview
  client: AccessApi
  refresh: () => Promise<unknown>
  onClose: () => void
}) {
  const { busy, toggle, holds } = useBuildAppsToggle(overview, client, refresh)
  const groups = orderedGroups(overview.groups).filter((g) => !g.is_system && !g.is_everyone)
  return (
    <Note tone="neutral" heading="Who can build apps" onDismiss={onClose} dismissLabel="Close">
      {groups.length === 0 ? (
        'No groups yet. Create a group, then let it build apps.'
      ) : (
        <>
          {groups.map((group) => {
            const on = holds(group.id)
            const name = groupName(group)
            return (
              <TagChip
                key={group.id}
                active={on}
                selectLabel={on ? `Stop ${name} building apps` : `Let ${name} build apps`}
                onSelect={() => {
                  if (busy === null) void toggle(group)
                }}
              >
                {name}
              </TagChip>
            )
          })}
        </>
      )}
    </Note>
  )
}

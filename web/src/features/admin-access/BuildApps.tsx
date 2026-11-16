import { Switch } from '@keboola/design'
import { useState } from 'react'
import { AppLink, Note, TagChip, matchesAllTerms } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { AccessApi, AccessOverview, OverviewGrant, OverviewGroup } from './api'
import { isEveryoneScoped, orderedGroups } from './groups'
import { groupHref, groupName } from './model'

export const BUILD_APPS = 'data_app_authoring'

const DESCRIPTION = 'Create, push and deploy data apps. Opening an app is granted per app.'

export function offersBuildApps(overview: AccessOverview): boolean {
  return overview.resources.some((resource) => resource.type_key === BUILD_APPS)
}

function everyoneGroup(overview: AccessOverview): OverviewGroup | undefined {
  return overview.groups.find((g) => g.is_everyone)
}

function everyoneBuildsApps(overview: AccessOverview): boolean {
  const everyoneId = everyoneGroup(overview)?.id
  return overview.grants.some(
    (g) => g.resource_type === BUILD_APPS && (isEveryoneScoped(g) || g.group_id === everyoneId),
  )
}

function buildAppsGrant(overview: AccessOverview, groupId: string): OverviewGrant | undefined {
  return overview.grants.find(
    (g) => g.group_id === groupId && g.resource_type === BUILD_APPS && !isEveryoneScoped(g),
  )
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

function EveryoneBuilds({ overview }: { overview: AccessOverview }) {
  const everyone = everyoneGroup(overview)
  return (
    <>
      Every account can build apps through{' '}
      {everyone ? <AppLink href={groupHref(everyone.id)}>Everyone</AppLink> : 'Everyone'}. Revoke
      Build apps there to choose groups instead.
    </>
  )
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
  const inherited = everyoneBuildsApps(overview)
  return (
    <Switch
      checked={inherited || holds(group.id)}
      disabled={inherited || busy !== null}
      onCheckedChange={() => void toggle(group)}
      description={inherited ? <EveryoneBuilds overview={overview} /> : DESCRIPTION}
    >
      Can build apps
    </Switch>
  )
}

export function WhoBuildsApps({
  overview,
  client,
  term,
  withMember,
  refresh,
  onClose,
}: {
  overview: AccessOverview
  client: AccessApi
  term: string
  withMember: ReadonlySet<string>
  refresh: () => Promise<unknown>
  onClose: () => void
}) {
  const { busy, toggle, holds } = useBuildAppsToggle(overview, client, refresh)
  const all = orderedGroups(overview.groups).filter((g) => !g.is_system && !g.is_everyone)
  const groups = term.trim()
    ? all.filter(
        (g) =>
          withMember.has(g.id) ||
          matchesAllTerms(`${groupName(g)} ${g.name} ${g.description ?? ''}`, term.trim()),
      )
    : all
  return (
    <Note tone="neutral" heading="Who can build apps" onDismiss={onClose} dismissLabel="Close">
      {everyoneBuildsApps(overview) ? (
        <EveryoneBuilds overview={overview} />
      ) : all.length === 0 ? (
        'No groups yet. Create a group, then let it build apps.'
      ) : groups.length === 0 ? (
        'No group matches your search.'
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

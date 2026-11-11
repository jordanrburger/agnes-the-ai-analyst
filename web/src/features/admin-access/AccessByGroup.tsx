import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { Badge } from '@keboola/design'
import {
  AppLink,
  ConfirmAction,
  DetailPage,
  Note,
  PrimaryActionButton,
  StateView,
  type DetailSection,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { SPLIT_QUERY, useNarrow } from '../../patterns/useNarrow'
import { OVERVIEW_KEY, accessApi, type OverviewGroup } from './api'
import { BuildAppsSwitch, WhoBuildsApps, offersBuildApps } from './BuildApps'
import { GroupDialog } from './GroupDialog'
import { GrantPicker, GrantTable } from './GroupGrants'
import { GroupList } from './GroupList'
import { GroupMembers } from './GroupMembers'
import { useConfirmOwned } from './ownedGroups'
import { WaitingList, useWaitingShares } from './GroupWaiting'
import {
  canRename,
  grantCount,
  grantsOf,
  isAdminGroup,
  isSuperAdminGroup,
  isSynced,
  loses,
  memberTotal,
  membersText,
  orderedGroups,
  originLabel,
} from './groups'
import { SuperAdmins } from './SuperAdmins'
import { groupHref, groupName } from './model'
import { pluralize } from '../../patterns/pluralize'

export interface AccessByGroupProps {
  api: ApiClient
  open: string | undefined
  term: string
  dialog: 'new' | 'edit' | 'grant' | undefined
  buildApps: boolean
  ownedGroups: boolean
  onSearch: (
    next: {
      open?: string
      q?: string
      dialog?: 'new' | 'edit' | 'grant'
      capability?: string
    },
    push?: boolean,
  ) => void
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

export function useAccessByGroup({
  api,
  open,
  term,
  dialog,
  buildApps,
  ownedGroups,
  onSearch,
}: AccessByGroupProps) {
  const client = useMemo(() => accessApi(api), [api])
  const queryClient = useQueryClient()
  const narrow = useNarrow(SPLIT_QUERY)
  const overview = useQuery({ queryKey: OVERVIEW_KEY, queryFn: client.overview })
  const confirmOwned = useConfirmOwned()
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: OVERVIEW_KEY }),
      queryClient.invalidateQueries({ queryKey: ['admin-access-member-search'] }),
    ])
  const waiting = useWaitingShares(api, refresh)
  const memberTerm = term.trim()
  const withMember = useQuery({
    queryKey: ['admin-access-member-search', memberTerm],
    queryFn: () => client.groupsWithMember(memberTerm),
    enabled: memberTerm.length >= 2,
  })
  const [deleting, setDeleting] = useState(false)
  const [busy, setBusy] = useState(false)
  const deletingNow = useRef(false)

  const groups = overview.data?.groups
  const ordered = orderedGroups(groups ?? [])
  const selected: OverviewGroup | undefined =
    ordered.find((g) => g.id === open) ?? (!narrow && !open ? ordered[0] : undefined)
  const badLink = Boolean(open) && overview.isSuccess && !ordered.some((g) => g.id === open)
  const selectedId = selected?.id
  useEffect(() => {
    setDeleting(false)
  }, [selectedId])
  const accountTotal = overview.data?.account_total ?? 0
  const failed = overview.error ? `Could not load access: ${errorText(overview.error)}` : undefined

  const memberMatches = new Set([
    ...(withMember.data?.ids ?? []),
    ...(withMember.data?.people ? ordered.filter((g) => g.is_everyone).map((g) => g.id) : []),
  ])

  const list = (
    <>
      <GroupList
        groups={groups}
        accountTotal={accountTotal}
        withMember={memberMatches}
        grants={(group) => (overview.data ? grantCount(overview.data, group) : 0)}
        waiting={(id) =>
          waiting.forGroup({
            id,
            is_everyone: ordered.find((g) => g.id === id)?.is_everyone ?? false,
          }).length
        }
        openId={selected?.id ?? null}
        term={term}
        onTerm={(q) => onSearch({ q: q || undefined })}
        onOpen={(id) => onSearch({ open: id, dialog: undefined }, true)}
        onNew={() => onSearch({ dialog: 'new' })}
        phone={narrow}
        pending={overview.isPending}
        failed={failed}
        notice={
          buildApps && overview.data && offersBuildApps(overview.data) ? (
            <WhoBuildsApps
              overview={overview.data}
              client={client}
              term={term}
              withMember={memberMatches}
              refresh={refresh}
              onClose={() => onSearch({ capability: undefined })}
            />
          ) : undefined
        }
      />
    </>
  )

  const remove = async () => {
    if (!selected || deletingNow.current) return
    deletingNow.current = true
    setBusy(true)
    try {
      const done = await confirmOwned.confirmable((confirm) =>
        client.deleteGroup(selected.id, confirm),
      )
      if (!done) return
      await refresh()
      toast.success(`${groupName(selected)} deleted`)
      setDeleting(false)
      onSearch({ open: undefined })
    } catch (error) {
      toast.error(`Could not delete ${groupName(selected)}: ${errorText(error)}`)
    } finally {
      deletingNow.current = false
      setBusy(false)
    }
  }

  const pane =
    selected && overview.data ? (
      <DetailPage<OverviewGroup>
        key={selected.id}
        query={{ data: selected, isPending: false, isError: false }}
        wide
        loading="Loading group"
        notFound="This group no longer exists."
        header={(group) => ({
          eyebrow: 'Group',
          title: groupName(group),
          subtitle: group.description || undefined,
          back: narrow ? { href: '/admin/access', label: 'Access' } : undefined,
          badges: originLabel(group) ? (
            <Badge color="gray-inverse">{originLabel(group)}</Badge>
          ) : undefined,
          facts: [
            { label: 'Members', value: membersText(group, accountTotal) },
            { label: 'Grants', value: String(grantCount(overview.data, group)) },
            ...(waiting.forGroup(group).length
              ? [{ label: 'Waiting', value: String(waiting.forGroup(group).length) }]
              : []),
          ],
          primaryAction: (
            <PrimaryActionButton
              action={{ label: 'Grant access', onClick: () => onSearch({ dialog: 'grant' }) }}
            />
          ),
          menu: [
            ...(isSynced(group)
              ? []
              : [
                  {
                    label: 'Edit name and description',
                    onSelect: () => onSearch({ dialog: 'edit' }),
                  },
                ]),
            ...(canRename(group)
              ? [{ label: 'Delete group', danger: true, onSelect: () => setDeleting(true) }]
              : []),
          ],
        })}
        notes={(group) =>
          isAdminGroup(group) ? (
            <Note tone="neutral">
              These are what admins can use with Admin mode paused. While it is on, admins reach
              everything regardless of them.
            </Note>
          ) : null
        }
        sections={(group) => {
          const grants = grantsOf(overview.data, group)
          const requests = waiting.forGroup(group)
          const everyone = ordered.find((g) => g.is_everyone)
          const inherited = everyone && !group.is_everyone ? grantCount(overview.data, everyone) : 0
          const sections: DetailSection[] = [
            isSuperAdminGroup(group)
              ? {
                  id: 'members',
                  title: 'Super admins',
                  body: <SuperAdmins client={client} refresh={refresh} />,
                }
              : {
                  id: 'members',
                  title: 'Members',
                  body: (
                    <GroupMembers
                      group={group}
                      client={client}
                      accountTotal={accountTotal}
                      refresh={refresh}
                      confirmable={confirmOwned.confirmable}
                    />
                  ),
                },
            ...(!group.is_everyone && offersBuildApps(overview.data)
              ? [
                  {
                    id: 'build-apps',
                    title: 'Apps',
                    body: (
                      <BuildAppsSwitch
                        group={group}
                        overview={overview.data}
                        client={client}
                        refresh={refresh}
                      />
                    ),
                  },
                ]
              : []),
            {
              id: 'access',
              title: 'Access',
              meta:
                !group.is_everyone && inherited > 0
                  ? `and everything Everyone has (${pluralize(inherited, 'grant')})`
                  : undefined,
              actions:
                !group.is_everyone && inherited > 0 && everyone ? (
                  <AppLink href={groupHref(everyone.id)}>Everyone</AppLink>
                ) : undefined,
              body: (
                <GrantTable
                  items={grants.changeHere}
                  mode="change"
                  group={group}
                  client={client}
                  refresh={refresh}
                />
              ),
            },
          ]
          if (requests.length > 0)
            sections.push({
              id: 'waiting',
              title: 'Waiting for approval',
              meta: group.is_everyone
                ? "Not granted yet. Each agent's owner asked to share it with every account."
                : "Not granted yet. Each agent's owner asked to share it with this group.",
              body: <WaitingList requests={requests} onReview={waiting.review.setOpenId} />,
            })
          if (grants.setElsewhere.length > 0)
            sections.push({
              id: 'elsewhere',
              title: 'Set elsewhere',
              meta: 'A revoke here cannot remove these; each opens the page that owns it.',
              body: (
                <GrantTable
                  items={grants.setElsewhere}
                  mode="elsewhere"
                  group={group}
                  client={client}
                  refresh={refresh}
                />
              ),
            })
          if (grants.dangling.length > 0)
            sections.push({
              id: 'dangling',
              title: 'Points at nothing',
              meta: 'The thing these were granted on is deleted or never existed. Revoke them, or keep deleted ones for the undo.',
              body: (
                <GrantTable
                  items={grants.dangling}
                  mode="dangling"
                  group={group}
                  client={client}
                  refresh={refresh}
                />
              ),
            })
          return sections
        }}
      >
        <ConfirmAction
          open={deleting}
          title={`Delete “${groupName(selected)}”?`}
          body={`${membersText(selected, accountTotal)} ${loses(memberTotal(selected, accountTotal))} the ${pluralize(grantCount(overview.data, selected), 'thing')} granted through this group. Their accounts and anything granted to them by another group are untouched. This cannot be undone.`}
          confirmLabel="Delete group"
          busyLabel="Deleting…"
          busy={busy}
          onCancel={() => setDeleting(false)}
          onConfirm={() => void remove()}
        />
        <GroupDialog
          open={dialog === 'edit' && !isSynced(selected)}
          mode="rename"
          initial={{ name: selected.name, description: selected.description ?? '' }}
          nameLocked={!canRename(selected)}
          onSave={async (values) => {
            const body = canRename(selected)
              ? { name: values.name, description: values.description }
              : { description: values.description }
            const done = await confirmOwned.confirmable((confirm) =>
              client.updateGroup(selected.id, body, confirm),
            )
            if (!done) return
            await refresh()
            toast.success(`${values.name || groupName(selected)} saved`)
          }}
          onClose={() => onSearch({ dialog: undefined })}
        />
      </DetailPage>
    ) : null

  return {
    list,
    pane,
    paneKey: selected?.id,
    recordOpen: Boolean(open),
    empty: overview.isPending ? (
      <StateView state="loading" message="Loading groups" />
    ) : badLink ? (
      <StateView
        state="not_found"
        message="That group does not exist any more. Pick one from the list."
      />
    ) : (
      <StateView state="empty" message="Pick a group to see its members and what it can use." />
    ),
    dialogs: (
      <>
        <GroupDialog
          open={dialog === 'new'}
          mode="create"
          initial={{ name: '', description: '' }}
          offerOwned={ownedGroups}
          onSave={async (values) => {
            const created = await client.createGroup(values.name, values.description, values.owned)
            await refresh()
            toast.success(`${values.name} created`)
            onSearch({ open: created.id, dialog: undefined }, true)
          }}
          onClose={() => onSearch({ dialog: undefined })}
        />
        {selected && overview.data ? (
          <GrantPicker
            open={dialog === 'grant'}
            group={selected}
            overview={overview.data}
            client={client}
            refresh={refresh}
            onClose={() => onSearch({ dialog: undefined })}
          />
        ) : null}
        {confirmOwned.dialog}
        {waiting.review.dialogs}
        {waiting.review.panel}
      </>
    ),
  }
}

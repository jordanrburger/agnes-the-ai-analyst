import { Button } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  ConfirmAction,
  DetailPage,
  matchesAllTerms,
  Note,
  PrimaryActionButton,
  StateView,
  type DetailSection,
} from '../../patterns'
import { viewHref } from '../../patterns/listState'
import { toast } from '../../patterns/toast'
import { SPLIT_QUERY, useNarrow } from '../../patterns/useNarrow'
import { GROUP_UNITS_KEY, MEMBERS_KEY, OVERVIEW_KEY, accessApi, type UnitChoice } from './api'
import { ChangeUnitDialog } from './ChangeUnitDialog'
import { BuildAppsSwitch, WhoBuildsApps, offersBuildApps } from './BuildApps'
import { GroupDialog } from './GroupDialog'
import { GrantPicker, GrantTable } from './GroupGrants'
import { GroupList } from './GroupList'
import { OriginBadge } from './OriginBadge'
import { GroupMembers } from './GroupMembers'
import { useConfirmOwned } from './ownedGroups'
import { WaitingList, useWaitingShares } from './GroupWaiting'
import {
  type AccessGroup,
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
import { isUnitGroup } from './unitGroups'

type GroupView = 'groups' | 'service-managed'
type GroupDialogKind = 'delete' | 'change-unit'

export interface AccessByGroupProps {
  api: ApiClient
  open: string | undefined
  view: 'service-managed' | undefined
  term: string
  dialog: 'new' | 'edit' | 'grant' | undefined
  buildApps: boolean
  ownedGroups: boolean
  unitGroups: boolean
  onSearch: (
    next: {
      open?: string
      view?: 'service-managed'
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
  view,
  term,
  dialog,
  buildApps,
  ownedGroups,
  unitGroups,
  onSearch,
}: AccessByGroupProps) {
  const client = useMemo(() => accessApi(api), [api])
  const queryClient = useQueryClient()
  const narrow = useNarrow(SPLIT_QUERY)
  const overview = useQuery({ queryKey: OVERVIEW_KEY, queryFn: client.overview })
  const confirmOwned = useConfirmOwned()
  const groupUnits = useQuery({ queryKey: GROUP_UNITS_KEY, queryFn: client.groupUnits })
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: OVERVIEW_KEY }),
      queryClient.invalidateQueries({ queryKey: GROUP_UNITS_KEY }),
      queryClient.invalidateQueries({ queryKey: ['admin-access-member-search'] }),
    ])
  const waiting = useWaitingShares(api, refresh)
  const memberTerm = term.trim()
  const withMember = useQuery({
    queryKey: ['admin-access-member-search', memberTerm],
    queryFn: () => client.groupsWithMember(memberTerm),
    enabled: memberTerm.length >= 2,
  })
  const [localDialog, setLocalDialog] = useState<{ groupId: string; kind: GroupDialogKind }>()
  const [busy, setBusy] = useState(false)
  const deletingNow = useRef(false)

  const groups = useMemo<AccessGroup[] | undefined>(
    () =>
      overview.data?.groups.map((group) => {
        const unit = groupUnits.data?.get(group.id)
        return unit ? { ...group, unit_path: unit.path, include_below: unit.includeBelow } : group
      }),
    [overview.data, groupUnits.data],
  )
  const ordered = orderedGroups(groups ?? [])
  const openedGroup = ordered.find((group) => group.id === open)
  const activeView: GroupView = !ownedGroups
    ? 'groups'
    : openedGroup
      ? openedGroup.service_managed
        ? 'service-managed'
        : 'groups'
      : (view ?? 'groups')
  const managedCount = ownedGroups ? ordered.filter((group) => group.service_managed).length : 0
  const viewGroups = ownedGroups
    ? ordered.filter(
        (group) => Boolean(group.service_managed) === (activeView === 'service-managed'),
      )
    : ordered
  const memberMatches = new Set([
    ...(withMember.data?.ids ?? []),
    ...(withMember.data?.people
      ? ordered.filter((group) => group.is_everyone).map((group) => group.id)
      : []),
  ])
  const visibleGroups = memberTerm
    ? viewGroups.filter(
        (group) =>
          memberMatches.has(group.id) ||
          matchesAllTerms(
            `${groupName(group)} ${group.name} ${group.description ?? ''}`,
            memberTerm,
          ),
      )
    : viewGroups
  const implicitGroup = ownedGroups ? visibleGroups[0] : ordered[0]
  const selected: AccessGroup | undefined =
    openedGroup ?? (!narrow && !open ? implicitGroup : undefined)
  const badLink = Boolean(open) && overview.isSuccess && !openedGroup
  const activeLocalDialog = localDialog?.groupId === open ? localDialog?.kind : undefined
  useEffect(() => {
    setLocalDialog((current) => (current?.groupId === open ? current : undefined))
  }, [open])
  const accountTotal = overview.data?.account_total ?? 0
  const failed = overview.error ? `Could not load access: ${errorText(overview.error)}` : undefined

  const showLocalDialog = (groupId: string, kind: GroupDialogKind) => {
    setLocalDialog({ groupId, kind })
    onSearch({ open: groupId })
  }
  const closeLocalDialog = () => setLocalDialog(undefined)

  const backHref = viewHref(
    '/admin/access',
    { q: term || undefined },
    activeView === 'service-managed' ? activeView : undefined,
  )

  const list = (
    <>
      <GroupList
        groups={visibleGroups}
        groupCount={ordered.length}
        tabs={
          ordered.length > 0 && (managedCount > 0 || activeView === 'service-managed')
            ? {
                label: 'Group views',
                items: [
                  { value: 'groups', label: 'Groups', count: ordered.length - managedCount },
                  { value: 'service-managed', label: 'Service-managed', count: managedCount },
                ],
                value: activeView,
                onChange: (value, via) =>
                  onSearch(
                    {
                      view: value === 'service-managed' ? value : undefined,
                      open: undefined,
                      dialog: undefined,
                    },
                    via === 'pointer',
                  ),
              }
            : undefined
        }
        emptyMessage={
          activeView === 'service-managed'
            ? 'Groups owned by service accounts appear here.'
            : 'No groups in this view yet. Use New group to create one.'
        }
        accountTotal={accountTotal}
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
              groups={visibleGroups}
              searching={Boolean(memberTerm)}
              refresh={refresh}
              onClose={() => onSearch({ capability: undefined })}
            />
          ) : undefined
        }
      />
    </>
  )

  const remove = async () => {
    if (!openedGroup || activeLocalDialog !== 'delete' || deletingNow.current) return
    deletingNow.current = true
    setBusy(true)
    try {
      const done = await confirmOwned.confirmable((confirm) =>
        client.deleteGroup(openedGroup.id, confirm),
      )
      if (!done) return
      await refresh()
      toast.success(`${groupName(openedGroup)} deleted`)
      closeLocalDialog()
      onSearch({ open: undefined })
    } catch (error) {
      toast.error(`Could not delete ${groupName(openedGroup)}: ${errorText(error)}`)
    } finally {
      deletingNow.current = false
      setBusy(false)
    }
  }

  const pane =
    selected && overview.data && !groupUnits.isPending ? (
      <DetailPage<AccessGroup>
        key={selected.id}
        query={{ data: selected, isPending: false, isError: false }}
        wide
        loading="Loading group"
        notFound="This group no longer exists."
        header={(group) => ({
          eyebrow: 'Group',
          title: groupName(group),
          subtitle: group.description || undefined,
          back: narrow ? { href: backHref, label: 'Access' } : undefined,
          badges: originLabel(group) ? <OriginBadge group={group} full /> : undefined,
          facts: [
            { label: 'Members', value: membersText(group, accountTotal) },
            { label: 'Grants', value: String(grantCount(overview.data, group)) },
            ...(waiting.forGroup(group).length
              ? [{ label: 'Waiting', value: String(waiting.forGroup(group).length) }]
              : []),
          ],
          primaryAction: (
            <PrimaryActionButton
              action={{
                label: 'Grant access',
                onClick: () => onSearch({ open: group.id, dialog: 'grant' }),
              }}
            />
          ),
          menu: [
            ...(isSynced(group)
              ? []
              : [
                  {
                    label: 'Edit name and description',
                    onSelect: () => onSearch({ open: group.id, dialog: 'edit' }),
                  },
                ]),
            ...(canRename(group)
              ? [
                  {
                    label: 'Delete group',
                    danger: true,
                    onSelect: () => showLocalDialog(group.id, 'delete'),
                  },
                ]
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
                  actions: isUnitGroup(group) ? (
                    <Button
                      size="small"
                      variant="secondary"
                      onClick={() => showLocalDialog(group.id, 'change-unit')}
                    >
                      Change unit
                    </Button>
                  ) : undefined,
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
          open={activeLocalDialog === 'delete'}
          title={`Delete “${groupName(selected)}”?`}
          body={`${membersText(selected, accountTotal)} ${loses(memberTotal(selected, accountTotal))} the ${pluralize(grantCount(overview.data, selected), 'thing')} granted through this group. Their accounts and anything granted to them by another group are untouched. This cannot be undone.`}
          confirmLabel="Delete group"
          busyLabel="Deleting…"
          busy={busy}
          onCancel={closeLocalDialog}
          onConfirm={() => void remove()}
        />
        {isUnitGroup(selected) && selected.unit_path ? (
          <ChangeUnitDialog
            open={activeLocalDialog === 'change-unit'}
            groupName={groupName(selected)}
            current={{ path: selected.unit_path, includeBelow: selected.include_below !== false }}
            preview={async (choice: UnitChoice) => {
              const answer = await client.repointUnitGroup(selected.id, choice, true)
              if (!answer.preview) throw new Error('No preview')
              return answer.preview
            }}
            save={(choice: UnitChoice) => client.repointUnitGroup(selected.id, choice, false)}
            onSaved={(result) => {
              void queryClient.invalidateQueries({ queryKey: [...MEMBERS_KEY, selected.id] })
              void refresh()
              toast.success(
                `${groupName(selected)} now follows the new unit: ${pluralize(result.joined, 'account')} joined, ${result.left} left`,
              )
            }}
            onClose={closeLocalDialog}
          />
        ) : null}
        <GroupDialog
          open={Boolean(openedGroup) && dialog === 'edit' && !isSynced(selected)}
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
    empty:
      overview.isPending || groupUnits.isPending ? (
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
          offerUnit={unitGroups ? { loadPreview: client.previewUnitGroup } : undefined}
          onSave={async (values) => {
            const created = values.unit
              ? await client.createUnitGroup(values.name, values.description, values.unit)
              : await client.createGroup(values.name, values.description, values.owned)
            await refresh()
            toast.success(
              'joined' in created
                ? `${values.name} created: ${pluralize(created.joined, 'account')} joined`
                : `${values.name} created`,
            )
            onSearch({ open: created.id, dialog: undefined }, true)
          }}
          onClose={() => onSearch({ dialog: undefined })}
        />
        {openedGroup && overview.data ? (
          <GrantPicker
            key={openedGroup.id}
            open={dialog === 'grant'}
            group={openedGroup}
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

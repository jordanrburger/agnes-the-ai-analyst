import { Button } from '@keboola/design'
import { useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import {
  ConfirmAction,
  IndexBody,
  ListSearch,
  ReadMore,
  SHARING_LABEL,
  matchesAllTerms,
  ResourceName,
  TIER_HELP,
  TIER_LABEL,
  selectColumn,
  type Column,
  type GrantTier,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import { GroupPicker } from '../data-package-builder/GroupPicker'
import type { AccessApi, OverviewGroup } from './api'
import { curatedDomainName, warnUnreachedCuration } from './curationWarning'
import { loses } from './groups'
import {
  groupHref,
  groupName,
  isTiered,
  takesEveryone,
  type Holder,
  type ResourceRow,
} from './model'
import { pluralize } from '../../patterns/pluralize'

const TIERS: { value: GrantTier; label: string }[] = [
  { value: 'available', label: TIER_LABEL.available },
  { value: 'required', label: TIER_LABEL.required },
]

export interface ResourceHoldersProps {
  row: ResourceRow
  groups: OverviewGroup[]
  accountTotal: number
  client: AccessApi
  sharing: boolean
  onSharingChange: (open: boolean) => void
  refresh: () => Promise<unknown>
}

export function ShareButton({ onClick }: { onClick: () => void }) {
  return (
    <Button variant="secondary" onClick={onClick}>
      Share
    </Button>
  )
}

function count(n: number, one: string, other: string) {
  return pluralize(n, one, other)
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

export function ResourceHolders({
  row,
  groups,
  accountTotal,
  client,
  sharing,
  onSharingChange,
  refresh,
}: ResourceHoldersProps) {
  const [revoking, setRevoking] = useState<Holder | null>(null)
  const { term, setTerm } = useUrlSearchTerm('holders_q', { count: row.holders.length })
  const holders = term.trim()
    ? row.holders.filter((holder) => matchesAllTerms(holder.name, term.trim()))
    : row.holders
  const [busy, setBusy] = useState(false)
  const tiered = isTiered(row.type)

  const columns: Column<Holder>[] = [
    {
      id: 'group',
      header: 'Group',
      col: { width: '55%' },
      cell: (holder) => (
        <ResourceName
          title={holder.name}
          href={holder.everyone ? undefined : groupHref(holder.grant.group_id)}
          meta={[
            holder.everyone
              ? 'Every account, and anyone who joins'
              : holder.members === null
                ? null
                : count(holder.members, 'member', 'members'),
            holder.grant.assigned_by_name || holder.grant.assigned_by
              ? `granted by ${holder.grant.assigned_by_name || holder.grant.assigned_by}`
              : null,
          ]
            .filter(Boolean)
            .join(' · ')}
        />
      ),
    },
  ]
  if (tiered)
    columns.push(
      selectColumn<Holder, GrantTier>({
        id: 'tier',
        header: <abbr title={TIER_HELP}>How they get it</abbr>,
        options: TIERS,
        value: (holder) => holder.tier,
        label: (holder) => `Tier for ${holder.name}`,
        readOnly: (holder) =>
          !holder.changeable || (!row.canRequire && holder.tier === 'available')
            ? TIER_LABEL[holder.tier]
            : null,
        onSave: async (holder, tier) => {
          await client.changeTier(holder.grant.id, tier)
          await refresh()
          toast.success(`${holder.name} now gets ${row.name} as ${TIER_LABEL[tier]}`)
        },
        failed: (holder, error) =>
          `Could not change the tier for ${holder.name}: ${errorText(error)}`,
      }),
    )

  const revoke = async () => {
    if (!revoking) return
    setBusy(true)
    try {
      await client.revoke(revoking.grant.id)
      await refresh()
      toast.success(`${revoking.name} no longer gets ${row.name}`)
      setRevoking(null)
    } catch (error) {
      toast.error(`Could not revoke ${revoking.name}: ${errorText(error)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      {row.description && <ReadMore lines={3}>{row.description}</ReadMore>}
      {(row.holders.length > 6 || (term !== '' && row.holders.length > 0)) && (
        <ListSearch
          count={row.holders.length}
          noun={{ one: 'group', other: 'groups' }}
          value={term}
          onChange={setTerm}
        />
      )}
      <IndexBody<Holder>
        columns={columns}
        rows={holders}
        rowKey={(holder) => holder.grant.id}
        tableExtraClassName="data-table--stack"
        state={
          row.holders.length === 0 ? 'empty' : holders.length === 0 ? 'nothing_found' : 'ready'
        }
        messages={{
          loading: 'Loading…',
          empty: 'Granted to nobody yet.',
          nothingFound: 'No group matches your search.',
        }}
        onClear={() => setTerm('')}
        emptyAction={
          <Button variant="secondary" onClick={() => onSharingChange(true)}>
            Share with a group
          </Button>
        }
        rowActions={{
          label: (holder) => `Actions for ${holder.name}`,
          menu: (holder) => [
            ...(holder.changeable
              ? [{ label: 'Revoke', danger: true, onSelect: () => setRevoking(holder) }]
              : []),
            ...(holder.managed?.href
              ? [
                  {
                    label: `Open ${holder.managed.surface || holder.managed.label}`,
                    href: holder.managed.href,
                  },
                ]
              : []),
          ],
        }}
      />
      <ConfirmAction
        open={revoking !== null}
        title={revoking ? `Revoke ${revoking.name}'s access to ${row.name}?` : ''}
        body={
          revoking?.everyone
            ? `Every account loses ${row.name}, unless a group also grants it.`
            : revoking
              ? revoking.members === null
                ? `Members of ${revoking.name} lose ${row.name}, unless another group also grants it.`
                : `${count(revoking.members, 'member', 'members')} of ${revoking.name} ${loses(revoking.members)} ${row.name}, unless another group also grants it.`
              : undefined
        }
        confirmLabel="Revoke"
        busyLabel="Revoking…"
        busy={busy}
        onCancel={() => setRevoking(null)}
        onConfirm={() => void revoke()}
      />
      <ShareWithGroups
        open={sharing}
        row={row}
        groups={groups}
        accountTotal={accountTotal}
        client={client}
        refresh={refresh}
        onClose={() => onSharingChange(false)}
      />
    </>
  )
}

function ShareWithGroups({
  open,
  row,
  groups,
  accountTotal,
  client,
  refresh,
  onClose,
}: {
  open: boolean
  row: ResourceRow
  groups: OverviewGroup[]
  accountTotal: number
  client: AccessApi
  refresh: () => Promise<unknown>
  onClose: () => void
}) {
  const navigate = useNavigate()
  const [chosen, setChosen] = useState<Record<string, GrantTier>>({})
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const carrier = groups.find((group) => group.is_everyone)
  const holding = new Set(row.holders.filter((h) => !h.everyone).map((h) => h.grant.group_id))
  const everyoneHolds = row.holders.some((h) => h.everyone)
  const candidates = [
    ...(carrier && takesEveryone(row.type) && !everyoneHolds
      ? [{ id: carrier.id, name: SHARING_LABEL.everyone, member_count: accountTotal }]
      : []),
    ...groups
      .filter((group) => !group.is_everyone && !holding.has(group.id))
      .map((group) => ({ ...group, name: groupName(group) }))
      .sort((a, b) => a.name.localeCompare(b.name)),
  ]
  const picked = Object.keys(chosen).length
  const close = () => {
    setChosen({})
    setError(undefined)
    onClose()
  }
  const submit = async () => {
    setBusy(true)
    setError(undefined)
    try {
      const result = await client.batch(
        Object.entries(chosen).map(([group_id, requirement]) => ({
          op: 'create',
          group_id,
          resource_type: row.type,
          resource_id: row.id,
          requirement: isTiered(row.type) ? requirement : undefined,
          scope: group_id === carrier?.id ? 'everyone' : undefined,
        })),
      )
      await refresh()
      if (result.follow_up_failed.length > 0)
        toast.error(
          `Shared ${row.name}. The grants are saved, but ${count(result.follow_up_failed.length, 'follow-up step', 'follow-up steps')} did not finish; members pick them up on their next sync.`,
        )
      else toast.success(`Shared ${row.name} with ${count(picked, 'group', 'groups')}`)
      warnUnreachedCuration(
        result.created,
        () => curatedDomainName(row.name),
        (href) => void navigate({ href }),
      )
      close()
    } catch (failure) {
      setError(errorText(failure))
    } finally {
      setBusy(false)
    }
  }
  return (
    <DialogShell
      open={open}
      title={`Share ${row.name}`}
      body="Groups without a grant of their own for this."
      error={error}
      onDismiss={busy ? () => {} : close}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={busy}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={picked === 0 ? 'Pick at least one group.' : undefined}
            onClick={() => void submit()}
          >
            {busy ? 'Sharing…' : picked > 1 ? `Share with ${picked} groups` : 'Share'}
          </Button>
        </>
      }
    >
      <GroupPicker
        groups={candidates}
        chosen={chosen}
        disabled={busy}
        tiered={isTiered(row.type) && row.canRequire}
        subject={row.name}
        onChange={setChosen}
      />
    </DialogShell>
  )
}

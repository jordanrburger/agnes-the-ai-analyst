import { useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import {
  ConfirmAction,
  IndexBody,
  ResourceName,
  ResourcePicker,
  TIER_HELP,
  TIER_LABEL,
  selectColumn,
  useSectionSubheadingLevel,
  type Column,
  type GrantTier,
  type IndexGroup,
  type PickerItem,
} from '../../patterns'
import { Segmented } from '../../patterns/Segmented'
import { toast } from '../../patterns/toast'
import type { AccessApi, AccessOverview, OverviewGroup } from './api'
import { curatedDomainName, warnUnreachedCuration } from './curationWarning'
import {
  heldBy,
  loses,
  notRequirable,
  pickerKinds,
  unavailableFor,
  type GroupGrant,
} from './groups'
import { groupName, isTiered, kindGlyph, resourceKey } from './model'
import { pluralize } from '../../patterns/pluralize'

const TIERS: { value: GrantTier; label: string }[] = [
  { value: 'available', label: TIER_LABEL.available },
  { value: 'required', label: TIER_LABEL.required },
]

function errorText(error: unknown) {
  return error instanceof Error ? error.message : String(error)
}

function byKind(items: GroupGrant[]): IndexGroup<GroupGrant>[] {
  const groups = new Map<string, IndexGroup<GroupGrant>>()
  for (const item of items) {
    const group = groups.get(item.row.type) ?? {
      key: item.row.type,
      label: item.row.typeDisplay,
      hint: item.row.typeDescription || undefined,
      rows: [],
    }
    group.rows.push(item)
    groups.set(item.row.type, group)
  }
  return [...groups.values()]
}

const nameColumn: Column<GroupGrant> = {
  id: 'what',
  header: 'What',
  col: { width: '60%' },
  cell: ({ row }) => (
    <ResourceName kind={kindGlyph(row.type)} title={row.name} meta={row.description || undefined} />
  ),
}

export type GrantTableMode = 'change' | 'elsewhere' | 'dangling'

export interface GrantTableProps {
  items: GroupGrant[]
  mode: GrantTableMode
  group: OverviewGroup
  client: AccessApi
  refresh: () => Promise<unknown>
}

export function GrantTable({ items, mode, group, client, refresh }: GrantTableProps) {
  const [revoking, setRevoking] = useState<GroupGrant | null>(null)
  const [busy, setBusy] = useState(false)
  const name = groupName(group)
  const subheadingLevel = useSectionSubheadingLevel()

  const tierColumn = selectColumn<GroupGrant, GrantTier>({
    id: 'tier',
    header: <abbr title={TIER_HELP}>How they get it</abbr>,
    options: TIERS,
    value: ({ holder }) => holder.tier,
    label: ({ row }) => `Tier of ${row.name} for ${name}`,
    readOnly: ({ row, holder }) => {
      if (!isTiered(row.type)) return <span className="index-cell-muted">—</span>
      if (
        mode === 'dangling' ||
        !holder.changeable ||
        (!row.canRequire && holder.tier === 'available')
      )
        return TIER_LABEL[holder.tier]
      return null
    },
    onSave: async ({ row, holder }, tier) => {
      await client.changeTier(holder.grant.id, tier)
      await refresh()
      toast.success(`${name} now gets ${row.name} as ${TIER_LABEL[tier]}`)
    },
    failed: ({ row }, error) => `Could not change the tier of ${row.name}: ${errorText(error)}`,
  })

  const managedColumn: Column<GroupGrant> = {
    id: 'by',
    header: 'Managed by',
    cell: ({ holder }) => holder.managed?.label ?? '—',
  }

  const revoke = async () => {
    if (!revoking) return
    setBusy(true)
    try {
      await client.revoke(revoking.holder.grant.id)
      await refresh()
      toast.success(`${name} no longer gets ${revoking.row.name}`)
      setRevoking(null)
    } catch (error) {
      toast.error(`Could not revoke ${revoking.row.name}: ${errorText(error)}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <IndexBody<GroupGrant>
        columns={mode === 'elsewhere' ? [nameColumn, managedColumn] : [nameColumn, tierColumn]}
        rows={items}
        rowKey={(item) => item.key}
        groups={mode === 'change' ? byKind(items) : undefined}
        groupHeadingLevel={subheadingLevel}
        tableExtraClassName="data-table--stack"
        state={items.length === 0 ? 'empty' : 'ready'}
        messages={{ loading: 'Loading grants', empty: `${name} is granted nothing here yet.` }}
        rowActions={{
          label: ({ row }) => `Actions for ${row.name}`,
          menu: (item) => [
            ...(mode !== 'elsewhere' && item.holder.changeable
              ? [{ label: 'Revoke', danger: true, onSelect: () => setRevoking(item) }]
              : []),
            ...(item.holder.managed?.href
              ? [
                  {
                    label: `Open ${item.holder.managed.surface || item.holder.managed.label}`,
                    href: item.holder.managed.href,
                  },
                ]
              : []),
          ],
        }}
      />
      <ConfirmAction
        open={revoking !== null}
        title={revoking ? `Revoke ${name}'s access to ${revoking.row.name}?` : ''}
        body={
          group.is_everyone
            ? 'Every account loses it, unless a group also grants it.'
            : `${pluralize(group.member_count, 'member')} of ${name} ${loses(group.member_count)} it, unless another group also grants it.`
        }
        confirmLabel="Revoke"
        busyLabel="Revoking…"
        busy={busy}
        onCancel={() => setRevoking(null)}
        onConfirm={() => void revoke()}
      />
    </>
  )
}

export function GrantPicker({
  open,
  group,
  overview,
  client,
  refresh,
  onClose,
}: {
  open: boolean
  group: OverviewGroup
  overview: AccessOverview
  client: AccessApi
  refresh: () => Promise<unknown>
  onClose: () => void
}) {
  const navigate = useNavigate()
  const [tier, setTier] = useState<GrantTier>('available')
  const name = groupName(group)
  const search = async (type: string, term: string): Promise<PickerItem[]> =>
    (await client.searchResources(type, term)).map((item) => ({
      id: String(item.resource_id ?? ''),
      kind: type,
      name: String(item.name ?? item.resource_id ?? ''),
      meta: typeof item.block_name === 'string' ? item.block_name : undefined,
    }))
  return (
    <ResourcePicker
      open={open}
      title={group.is_everyone ? 'Grant access to every account' : `Grant access to ${name}`}
      source={`grant-${group.id}`}
      kinds={pickerKinds(overview, search)}
      unavailable={unavailableFor(overview, group)}
      held={heldBy(overview, group)}
      empty="Nothing on this instance can be granted yet."
      lead={(chosen) => {
        const tiered = chosen.filter((item) => isTiered(item.kind))
        if (tiered.length === 0) return null
        const optionalOnly = notRequirable(overview)
        const stay =
          tier === 'required'
            ? tiered.filter((item) => optionalOnly.has(resourceKey(item.kind, item.id))).length
            : 0
        return (
          <>
            <abbr className="resource-picker__lead-label" title={TIER_HELP}>
              How they get it
            </abbr>
            <Segmented
              type="single"
              size="small"
              aria-label="How members get data packages, memory domains, plugins and skills"
              value={tier}
              onValueChange={(value) => value && setTier(value as GrantTier)}
            >
              {TIERS.map((t) => (
                <Segmented.Item key={t.value} value={t.value}>
                  {t.label}
                </Segmented.Item>
              ))}
            </Segmented>
            {stay > 0 && (
              <span className="resource-picker__lead-note">
                {stay === tiered.length
                  ? 'These stay Optional'
                  : `${pluralize(stay, 'stays', 'stay')} Optional`}
              </span>
            )}
          </>
        )
      }}
      submitLabel={(n) => (n > 1 ? `Grant ${n} items` : 'Grant access')}
      busyLabel="Granting…"
      onSubmit={async (chosen) => {
        const optionalOnly = notRequirable(overview)
        const downgraded = chosen.filter(
          (item) => tier === 'required' && optionalOnly.has(resourceKey(item.kind, item.id)),
        )
        const result = await client.batch(
          chosen.map((item) => ({
            op: 'create',
            group_id: group.id,
            resource_type: item.kind,
            resource_id: item.id,
            requirement: isTiered(item.kind)
              ? optionalOnly.has(resourceKey(item.kind, item.id))
                ? 'available'
                : tier
              : undefined,
            scope: group.is_everyone ? 'everyone' : undefined,
          })),
        )
        await refresh()
        const what = chosen.length === 1 ? (chosen[0]?.name ?? '1 item') : `${chosen.length} items`
        const note =
          downgraded.length > 0
            ? ` ${pluralize(downgraded.length, 'item was', 'items were')} added as ${TIER_LABEL.available}: only organization-published items can be ${TIER_LABEL.required}.`
            : ''
        if (result.follow_up_failed.length > 0)
          toast.error(
            `${name} now gets ${what}. The grants are saved, but ${pluralize(result.follow_up_failed.length, 'follow-up step')} did not finish; members pick them up on their next sync.${note}`,
          )
        else toast.success(`${name} now gets ${what}.${note}`)
        warnUnreachedCuration(
          result.created,
          (id) => curatedDomainName(chosen.find((item) => item.id === id)?.name),
          (href) => void navigate({ href }),
        )
        setTier('available')
      }}
      onDismiss={onClose}
    />
  )
}

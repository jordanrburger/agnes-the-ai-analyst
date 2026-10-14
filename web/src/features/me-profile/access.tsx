import { Badge, Link } from '@keboola/design'
import { useState } from 'react'
import {
  CollapsibleList,
  FactList,
  IndexSection,
  StateView,
  formatTimestamp,
  type Column,
  type Fact,
} from '../../patterns'
import { plural } from '../admin-users/format'
import type { AccessItem, EffectiveAccess, Membership } from './api'
import { policyReadout, policyVerdict } from './tablePolicy'

const SOURCE_LABELS: Record<string, string> = {
  google_sync: 'Synced from Google Workspace',
  microsoft_sync: 'Synced from Microsoft Entra ID',
  auto: 'Auto-joined — everyone here is a member',
  admin: 'Added by an admin',
}

export function sourceLabel(membership: Membership): string {
  const source = membership.source ?? ''
  const label = SOURCE_LABELS[source] ?? `Added via ${source || 'unknown'}`
  return membership.added_at
    ? `${label} · ${formatTimestamp(membership.added_at, { dateOnly: true })}`
    : label
}

export function GroupsBody({ memberships }: { memberships: Membership[] }) {
  if (memberships.length === 0)
    return (
      <StateView
        state="empty"
        message="No group memberships — you're not a member of any groups yet. Ask an admin to add you, or wait for the next Google Workspace sync if you sign in via Google."
      />
    )
  return (
    <CollapsibleList
      label="Your groups"
      initialCount={8}
      items={memberships.map((m) => ({
        id: m.id,
        summary: (
          <span>
            <strong>{m.display_name || m.name}</strong> — {sourceLabel(m)}
          </span>
        ),
        detail: m.description || undefined,
      }))}
    />
  )
}

function viaGroups(item: AccessItem): string[] {
  return item.via_groups
    .map((g) => (typeof g.group_name === 'string' ? g.group_name : null))
    .filter((name): name is string => !!name)
}

function itemHref(item: AccessItem): string | null {
  if (item.unresolved) return null
  if (item.resource_type === 'agent') return `/agents?open=${encodeURIComponent(item.resource_id)}`
  return item.href ?? null
}

const kindLabel = (item: AccessItem) => item.resource_type.replace(/_/g, ' ')

const accessColumns: Column<AccessItem>[] = [
  { id: 'kind', header: 'Kind', col: { width: '18%' }, cell: kindLabel },
  {
    id: 'name',
    header: 'Resource',
    cell: (item) => {
      const name = item.name || item.resource_id
      const href = itemHref(item)
      return (
        <span>
          {href ? <Link href={href}>{name}</Link> : name}
          {item.unresolved ? ' — no longer exists' : null}
        </span>
      )
    },
  },
  {
    id: 'via',
    header: 'Through',
    cell: (item) => (
      <span className="tw:flex tw:flex-wrap tw:gap-1">
        {viaGroups(item).map((g) => (
          <Badge key={g} color="gray-inverse">
            {g}
          </Badge>
        ))}
      </span>
    ),
  },
]

export function accessMeta(access: EffectiveAccess | undefined): string | undefined {
  return access ? plural(access.items.length, 'resource', 'resources') : undefined
}

export function AccessBody({
  query,
}: {
  query: { data: EffectiveAccess | undefined; isPending: boolean; isError: boolean; error: unknown }
}) {
  const [term, setTerm] = useState('')
  if (query.isError)
    return (
      <StateView
        state="failed"
        message="Failed to load — the effective-access readout could not be fetched. Reload to try again."
      />
    )
  return (
    <IndexSection
      title="Resources"
      query={{
        data: query.data?.items,
        isPending: query.isPending,
        isError: false,
        error: null,
      }}
      search={{
        label: 'Search resources',
        placeholder: 'Search resources…',
        value: term,
        onChange: setTerm,
        searchText: (item) => [
          item.name ?? '',
          item.resource_id,
          kindLabel(item),
          ...viaGroups(item),
        ],
      }}
      count={{ noun: 'resource' }}
      empty={
        <StateView
          state="empty"
          message="No resource access yet — resources are granted to groups; ask an admin to add you to one with the access you need."
        />
      }
      nothingFound={<StateView state="nothing_found" message="No resources match this search." />}
      body={{
        columns: accessColumns,
        rowKey: (item) => `${item.resource_type}:${item.resource_id}`,
        messages: { loading: 'Loading your access…', empty: '' },
      }}
    />
  )
}

export function PolicyBody({ access }: { access: EffectiveAccess }) {
  const readout = policyReadout(access.tables)
  if (!readout) return null
  const facts: Fact[] = readout.rows.map((row) => {
    const verdict = policyVerdict(row)
    return {
      key: row.table_id,
      label: row.table_id,
      value: verdict.detail ? `${verdict.text} — ${verdict.detail}` : verdict.text,
      tone: verdict.text === 'Every row' || /^\d/.test(verdict.text) ? undefined : 'warn',
    }
  })
  if (readout.hiddenText) facts.push({ key: 'more', label: 'More', value: readout.hiddenText })
  return (
    <div>
      <p>{readout.summary}</p>
      <FactList facts={facts} layout="rows" />
    </div>
  )
}

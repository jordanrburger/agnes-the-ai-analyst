import { Badge } from '@keboola/design'
import { useState } from 'react'
import {
  AppLink,
  CollapsibleList,
  FactList,
  IndexSection,
  Note,
  StateView,
  type Column,
  type Fact,
  type Facet,
  type FacetSelection,
  type IndexGroup,
} from '../../patterns'
import type { AccessItem, EffectiveAccess, Membership } from './api'
import { policyReadout, policyVerdict } from './tablePolicy'

const SOURCE_LABELS: Record<string, string> = {
  google_sync: 'Synced from Google Workspace',
  microsoft_sync: 'Synced from Microsoft Entra ID',
  okta_sync: 'Synced from Okta',
  keboola_sync: 'Synced from Keboola',
  admin: 'Added by an admin',
}

export function sourceLabel(membership: Membership): string {
  const source = membership.source ?? ''
  if (membership.name === 'Everyone' && membership.is_system) return 'Everyone is a member'
  if (source === 'auto') return 'Everyone is a member'
  if (source === 'system_seed') return 'Set up with this instance'
  return SOURCE_LABELS[source] ?? 'Member'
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
          <span className="tw:flex tw:flex-wrap tw:items-baseline tw:gap-x-2">
            <strong>{m.display_name || m.name}</strong>
            <span className="tw:text-sm tw:text-muted-foreground">{sourceLabel(m)}</span>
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

const KIND_PAGE: Record<string, (id: string) => string> = {
  agent: (id) => `/agents?open=${encodeURIComponent(id)}`,
  artifact: (id) => `/artifacts/${encodeURIComponent(id)}`,
  data_app: (id) => `/apps/detail/${encodeURIComponent(id)}`,
}

function itemHref(item: AccessItem, connections: ReadonlySet<string> | null): string | null {
  if (item.unresolved) return null
  if (item.resource_type === 'mcp_source')
    return connections?.has(item.resource_id)
      ? `/settings/connections?source=${encodeURIComponent(item.resource_id)}`
      : null
  return item.href ?? KIND_PAGE[item.resource_type]?.(item.resource_id) ?? null
}

const KIND_LABEL: Record<string, string> = {
  agent: 'Agent',
  artifact: 'Artifact',
  chat: 'Cloud chat',
  collection: 'Collection',
  corpus_file: 'File',
  data_app: 'App',
  data_package: 'Data package',
  marketplace_plugin: 'Plugin',
  mcp_source: 'Connection',
  memory_domain: 'Memory domain',
  recipe: 'Recipe',
  semantic_model: 'Semantic model',
  slack_channel: 'Slack channel',
  store_entity: 'Skill or plugin',
  table: 'Table',
}

const kindLabel = (item: AccessItem) => {
  const known = KIND_LABEL[item.resource_type]
  if (known) return known
  const words = item.resource_type.replace(/_/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const KIND_GROUP: Record<string, string> = {
  agent: 'Agents',
  artifact: 'Artifacts',
  chat: 'Cloud chat',
  collection: 'Collections',
  corpus_file: 'Files',
  data_app: 'Apps',
  data_package: 'Data packages',
  marketplace_plugin: 'Plugins',
  mcp_source: 'Connections',
  memory_domain: 'Memory domains',
  recipe: 'Recipes',
  semantic_model: 'Semantic models',
  slack_channel: 'Slack channels',
  store_entity: 'Skills and plugins',
  table: 'Tables',
}

function kindGroups(rows: AccessItem[]): IndexGroup<AccessItem>[] {
  const byKind = new Map<string, AccessItem[]>()
  for (const row of rows)
    byKind.set(row.resource_type, [...(byKind.get(row.resource_type) ?? []), row])
  return [...byKind.entries()]
    .map(([kind, items]) => ({
      key: kind,
      label: KIND_GROUP[kind] ?? `${kindLabel(items[0]!)}s`,
      rows: items,
    }))
    .sort((a, b) => String(a.label).localeCompare(String(b.label)))
}

const groupFacet: Facet<AccessItem> = {
  key: 'group',
  label: 'Through group',
  values: (item) => viaGroups(item),
  multi: true,
}

const accessColumns = (connections: ReadonlySet<string> | null): Column<AccessItem>[] => [
  {
    id: 'name',
    header: 'Resource',
    cell: (item) => {
      const name = item.name || item.resource_id
      const href = itemHref(item, connections)
      return (
        <span>
          {href ? <AppLink href={href}>{name}</AppLink> : name}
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

export function AccessBody({
  query,
  connections,
}: {
  connections: ReadonlySet<string> | null
  query: { data: EffectiveAccess | undefined; isPending: boolean; isError: boolean; error: unknown }
}) {
  const [term, setTerm] = useState('')
  const [selection, setSelection] = useState<FacetSelection>({})
  if (query.isError)
    return (
      <StateView
        state="failed"
        message="Failed to load — the effective-access readout could not be fetched. Reload to try again."
      />
    )
  const unknownConnections =
    connections === null && (query.data?.items ?? []).some((i) => i.resource_type === 'mcp_source')
  return (
    <>
      {unknownConnections ? (
        <Note tone="neutral">
          Links to your connections are not available right now. Open{' '}
          <AppLink href="/settings/connections">Settings › Connections</AppLink> to see them.
        </Note>
      ) : null}
      <IndexSection
        title="Resources"
        headless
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
        facets={{
          label: 'Filter resources',
          list: [groupFacet],
          selection,
          onChange: setSelection,
        }}
        count={{ noun: 'resource' }}
        empty={
          <StateView
            state="empty"
            message="No resource access yet — resources are granted to groups; ask an admin to add you to one with the access you need."
          />
        }
        nothingFound="No resources match this search."
        body={{
          columns: accessColumns(connections),
          groups: kindGroups,
          rowKey: (item) => `${item.resource_type}:${item.resource_id}`,
          messages: { loading: 'Loading your access…', empty: '' },
        }}
      />
    </>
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
    <div className="tw:flex tw:flex-col tw:gap-3">
      <p className="tw:m-0">{readout.summary}</p>
      <FactList facts={facts} layout="rows" />
    </div>
  )
}

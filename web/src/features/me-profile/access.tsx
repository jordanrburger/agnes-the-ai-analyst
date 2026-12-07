import { Badge } from '@keboola/design'
import { useState } from 'react'
import {
  AppLink,
  CollapsibleList,
  FactList,
  IndexSection,
  Note,
  LoadFailed,
  StateView,
  type Column,
  type Fact,
  type Facet,
  type FacetSelection,
  type IndexGroup,
} from '../../patterns'
import type { AccessItem, EffectiveAccess, Membership } from './api'
import { policyReadout, policyVerdict } from './tablePolicy'
import { pluralWord } from '../../patterns/pluralize'
import { useUrlSearchTerm } from '../../patterns/listState'

const SOURCE_LABELS: Record<string, string> = {
  google_sync: 'Synced from Google Workspace',
  microsoft_sync: 'Synced from Microsoft Entra ID',
  okta_sync: 'Synced from Okta',
  keboola_sync: 'Synced from Keboola',
  admin: 'Added by an admin',
}

const EVERYONE = 'Everyone'

const isEveryone = (membership: Membership) =>
  (membership.name === EVERYONE && !!membership.is_system) || membership.source === 'auto'

export function sourceLabel(membership: Membership): string {
  const source = membership.source ?? ''
  if (isEveryone(membership)) return 'Every account is in this group'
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
      search={{ text: (item) => item.words, noun: { one: 'group', other: 'groups' } }}
      label="Your groups"
      initialCount={8}
      items={memberships.map((m) => ({
        id: m.id,
        words: [m.display_name ?? '', m.name, sourceLabel(m)],
        summary: (
          <span className="tw:flex tw:min-w-0 tw:items-baseline tw:gap-x-2">
            <strong className="tw:min-w-0 tw:truncate" title={m.display_name || m.name}>
              {m.display_name || m.name}
            </strong>
            <span className="tw:shrink-0 tw:text-sm tw:text-muted-foreground">
              {sourceLabel(m)}
            </span>
          </span>
        ),
        detail: isEveryone(m) ? undefined : m.description || undefined,
      }))}
    />
  )
}

function viaGroups(item: AccessItem): string[] {
  const names = item.via_groups
    .map((g) => {
      if (g.kind === 'scope' || g.group_id === 'everyone') return EVERYONE
      return typeof g.group_name === 'string' ? g.group_name : null
    })
    .filter((name): name is string => !!name)
  return [...new Set(names)]
}

const SLUG = /^[a-z0-9]+(?:[-_/.][a-z0-9]+)+$/

export function readableName(item: AccessItem): string {
  const name = item.name || item.resource_id
  if (!SLUG.test(name)) return name
  const last = name.split('/').pop() ?? name
  const words = last.replace(/[-_.]+/g, ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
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
  teams_channel: 'Teams channel',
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
  marketplace_plugin: 'Skills and plugins',
  mcp_source: 'Connections',
  memory_domain: 'Memory domains',
  recipe: 'Recipes',
  semantic_model: 'Semantic models',
  slack_channel: 'Slack channels',
  teams_channel: 'Teams channels',
  store_entity: 'Skills and plugins',
  table: 'Tables',
}

function kindGroups(rows: AccessItem[]): IndexGroup<AccessItem>[] {
  const byLabel = new Map<string, AccessItem[]>()
  for (const row of rows) {
    const label = KIND_GROUP[row.resource_type] ?? `${kindLabel(row)}s`
    byLabel.set(label, [...(byLabel.get(label) ?? []), row])
  }
  return [...byLabel.entries()]
    .map(([label, items]) => ({
      key: label,
      label,
      rows: items.sort((a, b) => readableName(a).localeCompare(readableName(b))),
    }))
    .sort((a, b) => a.label.localeCompare(b.label))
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
      const name = readableName(item)
      const href = itemHref(item, connections)
      return <span>{href ? <AppLink href={href}>{name}</AppLink> : name}</span>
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
  query: {
    data: EffectiveAccess | undefined
    isPending: boolean
    isError: boolean
    error: unknown
    refetch: () => unknown
  }
}) {
  const { term, setTerm } = useUrlSearchTerm()
  const [selection, setSelection] = useState<FacetSelection>({})
  if (query.isError) return <LoadFailed what="your effective access" query={query} />
  const live = query.data?.items.filter((item) => !item.unresolved)
  const gone = (query.data?.items.length ?? 0) - (live?.length ?? 0)
  const unknownConnections =
    connections === null && (live ?? []).some((i) => i.resource_type === 'mcp_source')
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
          data: live,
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
            readableName(item),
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
      {gone > 0 ? (
        <p className="tw:m-0 tw:mt-3 tw:text-sm tw:text-muted-foreground">
          {`${gone} more ${pluralWord(gone, 'grant points to something that was removed, so it is', 'grants point to things that were removed, so they are')} not listed.`}
        </p>
      ) : null}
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

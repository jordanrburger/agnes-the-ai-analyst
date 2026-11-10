import type { Facet, GrantTier } from '../../patterns'
import type { KindGlyphName } from '../../patterns/KindGlyph'
import { SHARING_LABEL, TIER_LABEL } from '../../patterns'
import type { AccessOverview, OverviewGrant, OverviewGroup } from './api'
import { readableFileName } from '../../patterns/fileName'
import { pluralize } from '../../patterns/pluralize'

export interface ManagedBy {
  label: string
  surface?: string | null
  href?: string | null
  revocable: boolean
  reason?: string | null
}

export interface Holder {
  grant: OverviewGrant
  everyone: boolean
  name: string
  members: number | null
  tier: GrantTier
  managed: ManagedBy | null
  changeable: boolean
}

export interface ResourceRow {
  key: string
  type: string
  typeDisplay: string
  typeDescription: string
  family: string
  id: string
  name: string
  description: string
  owner: string
  ownerEmail?: string
  blockName: string
  canRequire: boolean
  holders: Holder[]
}

export interface FamilySection {
  key: string
  name: string
  blurb: string
  rows: ResourceRow[]
}

const TIERED = new Set([
  'data_package',
  'memory_domain',
  'memory_item',
  'marketplace_plugin',
  'store_entity',
])

const SCOPE_WITHHELD = new Set([
  'slack_channel',
  'teams_channel',
  'table',
  'memory_domain',
  'memory_item',
  'memory_domain_curation',
  'decision_domain',
])

const GLYPH: Record<string, KindGlyphName> = {
  data_package: 'data',
  memory_domain: 'memory',
  memory_item: 'memory',
  semantic_model: 'definitions',
  recipe: 'recipe',
  marketplace_plugin: 'plugins',
  store_entity: 'skill',
  data_app: 'app',
  agent: 'agent',
  collection: 'collection',
  corpus_file: 'doc',
  knowledge_digest: 'doc',
  artifact: 'doc',
  mcp_source: 'connection',
  decision_domain: 'bulb',
  memory_domain_curation: 'memory',
  data_app_authoring: 'app',
  chat: 'chat',
  slack_channel: 'chat',
  teams_channel: 'chat',
  wallet: 'wallet',
}

export const NOBODY = 'Nobody'
export const ORIGIN_HERE = 'Granted here'
export const ORIGIN_OWNER = 'Shared by an owner'
export const ORIGIN_ELSEWHERE = 'Managed elsewhere'

export function kindGlyph(type: string): KindGlyphName {
  return GLYPH[type] ?? 'fallback'
}

export function isTiered(type: string): boolean {
  return TIERED.has(type)
}

export function takesEveryone(type: string): boolean {
  return !SCOPE_WITHHELD.has(type)
}

export function resourceKey(type: string, id: string): string {
  return `${type}:${id}`
}

export function groupHref(groupId: string): string {
  return `/admin/access?open=${encodeURIComponent(groupId)}`
}

export function groupName(group: Pick<OverviewGroup, 'display_name' | 'name'>): string {
  return group.display_name || group.name
}

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function managedOf(raw: unknown): ManagedBy | null {
  if (!raw || typeof raw !== 'object') return null
  const value = raw as Record<string, unknown>
  return {
    label: text(value.label) || 'another page',
    surface: text(value.surface) || null,
    href: text(value.href) || null,
    revocable: value.revocable === true,
    reason: text(value.reason) || null,
  }
}

function holderOf(grant: OverviewGrant, groups: Map<string, OverviewGroup>): Holder {
  const everyone = grant.audience === 'everyone' || grant.scope === 'everyone'
  const group = groups.get(grant.group_id)
  const managed = managedOf(grant.managed_by)
  return {
    grant,
    everyone,
    name: everyone ? SHARING_LABEL.everyone : group ? groupName(group) : 'A deleted group',
    members: everyone ? null : (group?.member_count ?? null),
    tier: grant.requirement === 'required' ? 'required' : 'available',
    managed,
    changeable: grant.section !== 'set_elsewhere' && (managed === null || managed.revocable),
  }
}

export function buildSections(overview: AccessOverview): FamilySection[] {
  const groups = new Map(overview.groups.map((g) => [g.id, g]))
  const held = new Map<string, Holder[]>()
  for (const grant of overview.grants) {
    const key = resourceKey(grant.resource_type, grant.resource_id)
    const list = held.get(key) ?? []
    list.push(holderOf(grant, groups))
    held.set(key, list)
  }
  const byFamily = new Map<string, ResourceRow[]>()
  const seen = new Set<string>()
  for (const resource of overview.resources) {
    for (const block of resource.blocks) {
      const items = Array.isArray(block.items) ? (block.items as Record<string, unknown>[]) : []
      for (const item of items) {
        const id = text(item.resource_id)
        if (!id) continue
        const key = resourceKey(resource.type_key, id)
        seen.add(key)
        const holders = (held.get(key) ?? []).sort(
          (a, b) => Number(b.everyone) - Number(a.everyone) || a.name.localeCompare(b.name),
        )
        const rows = byFamily.get(resource.family) ?? []
        rows.push({
          key,
          type: resource.type_key,
          typeDisplay: resource.type_display,
          typeDescription: resource.type_description ?? '',
          family: resource.family,
          id,
          name: readableResourceName(resource.type_key, text(item.name) || id),
          description: text(item.description),
          owner: text(item.owner_email),
          blockName: text(block.name),
          canRequire: resource.type_key !== 'store_entity' || item.can_require !== false,
          holders,
        })
        byFamily.set(resource.family, rows)
      }
    }
  }
  const kinds = new Map(overview.resources.map((r) => [r.type_key, r]))
  for (const [key, holders] of held) {
    const grant = holders[0]?.grant
    const resource = grant ? kinds.get(grant.resource_type) : undefined
    if (!grant || !resource || seen.has(key)) continue
    const dangling = holders.find((h) => h.grant.dangling_status)?.grant.dangling_status
    const rows = byFamily.get(resource.family) ?? []
    rows.push({
      key,
      type: resource.type_key,
      typeDisplay: resource.type_display,
      typeDescription: resource.type_description ?? '',
      family: resource.family,
      id: grant.resource_id,
      name: grant.resource_id,
      description:
        dangling === 'missing'
          ? 'Points at nothing: this id never existed, so no restore brings it back.'
          : dangling
            ? 'Points at nothing: deleted. The grant is kept so the delete can be undone.'
            : '',
      owner: '',
      blockName: '',
      canRequire: true,
      holders,
    })
    byFamily.set(resource.family, rows)
  }
  return overview.families
    .map((family) => ({
      key: family.key,
      name: family.display_name,
      blurb: family.blurb ?? '',
      rows: (byFamily.get(family.key) ?? []).sort(
        (a, b) => a.typeDisplay.localeCompare(b.typeDisplay) || a.name.localeCompare(b.name),
      ),
    }))
    .filter((family) => family.rows.length > 0)
}

const FILE_TYPES = new Set(['corpus_file', 'collection'])

export function readableResourceName(type: string, name: string): string {
  return FILE_TYPES.has(type) ? readableFileName(name) : name
}

export function withOwnerNames(
  sections: FamilySection[],
  names: ReadonlyMap<string, string> | undefined,
): FamilySection[] {
  if (!names || names.size === 0) return sections
  return sections.map((section) => ({
    ...section,
    rows: section.rows.map((row) => {
      const name = row.owner ? names.get(row.owner.toLowerCase()) : undefined
      return name ? { ...row, owner: name, ownerEmail: row.owner } : row
    }),
  }))
}

export function withFoundItems(
  overview: AccessOverview,
  sections: FamilySection[],
  type: string,
  items: Record<string, unknown>[],
): FamilySection[] {
  const resource = overview.resources.find((r) => r.type_key === type)
  if (!resource || items.length === 0) return sections
  const groups = new Map(overview.groups.map((g) => [g.id, g]))
  const known = new Set(sections.flatMap((s) => s.rows.map((r) => r.key)))
  const extra: ResourceRow[] = []
  for (const item of items) {
    const id = text(item.resource_id)
    const key = resourceKey(type, id)
    if (!id || known.has(key)) continue
    known.add(key)
    extra.push({
      key,
      type,
      typeDisplay: resource.type_display,
      typeDescription: resource.type_description ?? '',
      family: resource.family,
      id,
      name: readableResourceName(type, text(item.name) || id),
      description: text(item.description),
      owner: text(item.owner_email),
      blockName: text(item.block_name),
      canRequire: true,
      holders: overview.grants
        .filter((g) => g.resource_type === type && g.resource_id === id)
        .map((g) => holderOf(g, groups)),
    })
  }
  if (extra.length === 0) return sections
  const has = sections.some((s) => s.key === resource.family)
  const family = overview.families.find((f) => f.key === resource.family)
  const base = has
    ? sections
    : [
        ...sections,
        {
          key: resource.family,
          name: family?.display_name ?? resource.family_display,
          blurb: family?.blurb ?? '',
          rows: [],
        },
      ]
  return base.map((s) => (s.key === resource.family ? { ...s, rows: [...s.rows, ...extra] } : s))
}

export function reachOf(row: ResourceRow): string {
  if (row.holders.length === 0) return NOBODY
  return row.holders.some((h) => h.everyone) ? SHARING_LABEL.everyone : SHARING_LABEL.groups
}

export function reachText(row: ResourceRow): string {
  if (row.holders.length === 0) return 'Granted to nobody'
  if (row.holders.some((h) => h.everyone)) return 'Everyone, and anyone who joins'
  const n = row.holders.length
  return pluralize(n, 'group')
}

function originOf(holder: Holder): string {
  if (holder.managed && !holder.managed.revocable) return ORIGIN_ELSEWHERE
  if (holder.grant.source === 'library_sharing') return ORIGIN_OWNER
  return ORIGIN_HERE
}

export function resourceFacets(sections: FamilySection[]): Facet<ResourceRow>[] {
  const kinds = new Map(
    sections.flatMap((s) => s.rows.map((r) => [r.type, r.typeDisplay] as const)),
  )
  return [
    {
      key: 'kind',
      label: 'Kind',
      values: (row) => [row.type],
      display: (type) => kinds.get(type) ?? type,
    },
    {
      key: 'reach',
      label: 'Who has it',
      values: (row) => [reachOf(row)],
      order: [SHARING_LABEL.everyone, SHARING_LABEL.groups, NOBODY],
    },
    {
      key: 'tier',
      label: 'Tier',
      values: (row) =>
        isTiered(row.type) ? [...new Set(row.holders.map((h) => TIER_LABEL[h.tier]))] : [],
    },
    {
      key: 'origin',
      label: 'Where it came from',
      values: (row) => [...new Set(row.holders.map(originOf))],
    },
  ]
}

export function resourceSearchText(row: ResourceRow): string[] {
  return [
    row.name,
    row.id,
    row.owner,
    row.ownerEmail ?? '',
    row.blockName,
    row.typeDisplay,
    row.description,
  ]
}

export function findRow(
  sections: FamilySection[],
  key: string | undefined,
): ResourceRow | undefined {
  if (!key) return undefined
  for (const section of sections) {
    const row = section.rows.find((r) => r.key === key)
    if (row) return row
  }
  return undefined
}

export function packagesHolding(overview: AccessOverview, tableId: string): ResourceRow[] {
  const packages = overview.resources.find((r) => r.type_key === 'data_package')
  if (!packages) return []
  const keys = new Set<string>()
  for (const block of packages.blocks) {
    const items = Array.isArray(block.items) ? (block.items as Record<string, unknown>[]) : []
    for (const item of items) {
      const contains = Array.isArray(item.contains) ? item.contains : []
      if (contains.includes(tableId)) keys.add(resourceKey('data_package', text(item.resource_id)))
    }
  }
  return buildSections(overview)
    .flatMap((s) => s.rows)
    .filter((row) => keys.has(row.key))
}

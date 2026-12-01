import { matchesAllTerms } from '../../patterns/quickFilter'
import { hasSlugName, humanize, ownerName } from './display'
import type { Facet } from '../../patterns'
import { agentsState } from './AgentsUseIt'
import { IN_STACK, type Entry, type LibraryPage } from './types'

export const AGENTS_ON = 'Added'
export const AGENTS_OFF = 'Not added'
export const AGENTS_ALWAYS = 'Always on'
export const LEGACY_AGENTS_VALUES: Record<string, string> = {
  On: AGENTS_ON,
  Off: AGENTS_OFF,
  Always: AGENTS_ALWAYS,
  Required: AGENTS_ALWAYS,
  'Not added yet': AGENTS_OFF,
}

function agentsValue(entry: Entry): string[] {
  const mode = agentsState(entry).mode
  if (mode === 'none') return []
  if (mode === 'always') return [AGENTS_ALWAYS]
  if (entry.page.stack_locked) return [AGENTS_ALWAYS]
  return [entry.page.stack_state === IN_STACK ? AGENTS_ON : AGENTS_OFF]
}

export const ADMIN_VISIBLE = 'Visible to you as admin'

export const TRUST_VERIFIED = 'Verified'
export const TRUST_COMMUNITY = 'Community'
export const FLEA_MARKET = 'Flea Market'
const TRUSTED_LEVELS = new Set(['org', 'verified'])
const TRUST_SECTIONS = new Set(['skill', 'plugin'])

function trustValue(entry: Entry): string[] {
  if (!TRUST_SECTIONS.has(entry.section.key)) return []
  return [TRUSTED_LEVELS.has(entry.page.trust_level) ? TRUST_VERIFIED : TRUST_COMMUNITY]
}

const OWNERSHIP_LABELS: Record<string, string> = {
  mine: 'Created by you',
  shared_by_me: 'Shared by you',
  shared_with_me: 'Shared with you',
  admin_visible: ADMIN_VISIBLE,
}

const AGE_BUCKETS = [
  { label: 'Last 7 days', days: 7 },
  { label: 'Last 30 days', days: 30 },
  { label: 'Last 90 days', days: 90 },
] as const
const DAY_MS = 24 * 60 * 60 * 1000

export function ageLabels(iso: string | null | undefined, now: number): string[] {
  if (!iso) return []
  const added = Date.parse(iso)
  if (Number.isNaN(added)) return []
  return AGE_BUCKETS.filter((b) => now - added <= b.days * DAY_MS).map((b) => b.label)
}

interface Spec {
  key: string
  label: string
  values: (entry: Entry) => string[]
  needsChoice: boolean
  order?: readonly string[]
}

const one = (value: string | null | undefined) => (value ? [value] : [])

function specs(entityFacets: LibraryPage['entity_facets'], now: number): Spec[] {
  return [
    {
      key: 'avail',
      label: 'Agents use it',
      values: agentsValue,
      needsChoice: true,
      order: [AGENTS_ON, AGENTS_ALWAYS, AGENTS_OFF],
    },
    {
      key: 'kind',
      label: 'Kind',
      values: (e: Entry) => one(e.section.label),
      needsChoice: true,
    },
    ...entityFacets.map((facet) => ({
      key: facet.key,
      label: facet.label,
      values: (e: Entry) =>
        (
          ((e.page as unknown as Record<string, unknown>)[`entity_${facet.key}`] as string[]) ?? []
        ).slice(),
      needsChoice: false,
    })),
    { key: 'tag', label: 'Tags', values: (e) => e.page.tags, needsChoice: false },
    {
      key: 'trust',
      label: 'Trust',
      values: trustValue,
      needsChoice: false,
      order: [TRUST_VERIFIED, TRUST_COMMUNITY],
    },
    {
      key: 'marketplace',
      label: 'Marketplace',
      values: (e) => one(e.page.marketplace_label),
      needsChoice: false,
    },
    {
      key: 'added',
      label: 'Added',
      values: (e) => ageLabels(e.page.added_iso, now),
      needsChoice: false,
      order: AGE_BUCKETS.map((b) => b.label),
    },
    {
      key: 'sharing',
      label: 'Sharing',
      values: (e) => one(OWNERSHIP_LABELS[e.page.ownership]),
      needsChoice: false,
      order: Object.values(OWNERSHIP_LABELS),
    },
    {
      key: 'owner',
      label: 'Owner',
      values: (e) => one(ownerName(e.page.owner_label)),
      needsChoice: true,
    },
    { key: 'source', label: 'Source', values: (e) => one(e.page.origin_label), needsChoice: false },
    { key: 'format', label: 'File format', values: (e) => e.page.format_keys, needsChoice: false },
    {
      key: 'access',
      label: 'Access',
      values: (e) => one(e.page.requirement_label),
      needsChoice: true,
    },
  ]
}

export function buildFacets(
  entries: Entry[],
  entityFacets: LibraryPage['entity_facets'],
  now: number = Date.now(),
): Facet<Entry>[] {
  const out: Facet<Entry>[] = []
  for (const spec of specs(entityFacets, now)) {
    const distinct = new Set(entries.flatMap(spec.values))
    if (distinct.size === 0) continue
    if (spec.needsChoice && distinct.size < 2) continue
    out.push({
      key: spec.key,
      label: spec.label,
      values: spec.values,
      multi: true,
      order: spec.order,
    })
  }
  return out
}

export function entrySearchText(entry: Entry): string[] {
  const { page } = entry
  return [
    entry.name,
    hasSlugName(entry) ? humanize(entry.name) : '',
    entry.description,
    page.type_label,
    page.owner_label,
    page.match_terms,
    ...page.tags,
  ]
}

export function matchesTerm(entry: Entry, term: string): boolean {
  return matchesAllTerms(entrySearchText(entry), term)
}

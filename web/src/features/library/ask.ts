import type { AskIntent, AskVocabulary } from '../../patterns/askQuery'
import type { FacetSelection } from '../../patterns/facets'
import { isOrganizationOwner, ownerName } from './display'
import { tabOfSection } from './state'
import type { Entry, LibrarySection, Surface, ViewId } from './types'

export const YOU = 'You'

const SLICE_WORDS: Record<Surface, Record<string, string>> = {
  library: {
    data: 'data',
    dataset: 'data_package',
    'data package': 'data_package',
    table: 'data_app_table',
    recipe: 'recipe',
    analysis: 'recipe',
    file: 'files',
    document: 'files',
    pdf: 'files',
    csv: 'files',
    spreadsheet: 'files',
    folder: 'files',
    memory: 'memory_domain',
    note: 'memory_domain',
  },
  plugins: {
    skill: 'skill',
    plugin: 'plugin',
    connection: 'mcp_source',
    tool: 'mcp_source',
    integration: 'mcp_source',
  },
}

export const ASK_PLACEHOLDERS: Record<Surface, string> = {
  library: 'Ask or search, e.g. files Dana added this week',
  plugins: 'Ask or search, e.g. skills I made',
}

const knownOwners = new Set<string>()

export function readableName(owner: string): string {
  if (!owner.includes('@')) return owner
  return (owner.split('@')[0] ?? owner)
    .split(/[._-]+/)
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(' ')
}

export function rememberOwners(entries: readonly Entry[]): string[] {
  for (const entry of entries) {
    const owner = ownerName(entry.page.owner_label)
    if (owner && owner !== YOU && !isOrganizationOwner(owner)) knownOwners.add(owner)
  }
  return [...knownOwners]
}

export function askVocabulary(surface: Surface, owners: readonly string[]): AskVocabulary {
  return {
    kinds: SLICE_WORDS[surface],
    people: owners.map((id) => ({ id, name: readableName(id) })),
    scopes: { mine: 'mine' },
    sinceBuckets: surface === 'library' ? [7, 30, 90] : [],
    labels: { kind: 'Kind', person: 'Owner', since: 'Added', text: 'Search' },
  }
}

const sinceBucket = (days: number) =>
  days <= 7 ? 'Last 7 days' : days <= 30 ? 'Last 30 days' : 'Last 90 days'

export interface AskOutcome {
  view: ViewId | undefined
  selection: FacetSelection
}

export function askOutcome(
  intent: AskIntent,
  {
    selection,
    sections,
    facetKeys,
    hasYou,
  }: {
    selection: FacetSelection
    sections: readonly LibrarySection[]
    facetKeys: ReadonlySet<string>
    hasYou: boolean
  },
): AskOutcome {
  const next: Record<string, readonly string[]> = { ...selection }
  delete next.kind
  const slices = new Set(
    intent.kinds.map((kind) => (kind === 'data' ? 'data' : tabOfSection(kind))).filter(Boolean),
  )
  const sectionKinds = intent.kinds.filter((kind) => kind !== 'data')
  const labels = sections
    .filter((section) => sectionKinds.includes(section.key))
    .map((section) => section.label)
  const single = slices.size === 1 ? ([...slices][0] as ViewId) : undefined
  const wholeSlice =
    single !== undefined &&
    (intent.kinds.includes('data') ||
      sections.every((s) => tabOfSection(s.key) !== single || sectionKinds.includes(s.key)))
  if (labels.length > 0 && !wholeSlice) next.kind = labels
  const owners = [...intent.people]
  if (intent.scope === 'mine' && hasYou) owners.push(YOU)
  if (owners.length > 0) next.owner = owners
  if (intent.sinceDays !== null && facetKeys.has('added'))
    next.added = [sinceBucket(intent.sinceDays)]
  return { view: single, selection: next }
}

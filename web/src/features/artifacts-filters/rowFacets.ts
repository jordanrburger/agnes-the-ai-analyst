import type { Facet, FacetMatch } from '../../patterns/facets'
import type { ArtifactRowData } from './types'
import {
  APP,
  APP_STATES,
  APP_TYPES,
  HOSTING,
  PAGE,
  SPACE,
  appStateWord,
  hostingOf,
  kindOf,
} from './appRows'
import { appType, HOSTING_LABEL, hostingWord } from '../data-apps-index/state'
import { accessShort, ownerName } from './columns'
import {
  DRAFT,
  FINAL,
  LIVE_DATA,
  REPORT,
  STATIC_DATA,
  YOU,
  originLabel,
  type FacetKey,
  type Place,
} from './state'

const DAY_MS = 86_400_000

export const EDITED = ['Today', 'Last 7 days', 'Last 30 days', 'Older than 30 days'] as const

function startOfDay(date: Date): number {
  return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime()
}

export function editedBuckets(iso: string | null | undefined, now: Date): string[] {
  if (!iso) return []
  const at = new Date(iso).getTime()
  if (Number.isNaN(at)) return []
  const age = now.getTime() - at
  const out: string[] = []
  if (at >= startOfDay(now)) out.push('Today')
  if (age <= 7 * DAY_MS) out.push('Last 7 days')
  if (age <= 30 * DAY_MS) out.push('Last 30 days')
  else out.push('Older than 30 days')
  return out
}

const ACCESS = ['Private', 'People and groups', 'Everyone', 'Public link'] as const
const COMMENTS = ['Has open comments', 'No open comments'] as const

export type RowFacet = Facet<ArtifactRowData> & { key: FacetKey }

export const PAGE_ONLY_FACETS: ReadonlySet<FacetKey> = new Set([
  'origin',
  'tags',
  'data',
  'topic',
  'comments',
])

export const APP_ONLY_FACETS: ReadonlySet<FacetKey> = new Set(['hosting', 'type'])

function appStatusValues(app: NonNullable<ArtifactRowData['app']>): string[] {
  const label = appStateWord(app)
  return label ? [label] : []
}

export interface TagMatch {
  match: FacetMatch
  onMatchChange: (match: FacetMatch) => void
  topicMatch?: FacetMatch
  onTopicMatchChange?: (match: FacetMatch) => void
}

const spaceTitles = new Map<string, string>()

export function rowFacets(
  me: string | null,
  place: Place,
  tagMatch?: TagMatch,
  now = new Date(),
  readable = false,
): RowFacet[] {
  const facets: RowFacet[] = [
    {
      key: 'kind',
      label: 'Kind',
      values: (row) =>
        !row.app && (row.verifiable_numbers ?? 0) > 0 ? [kindOf(row), REPORT] : [kindOf(row)],
      order: [PAGE, SPACE, REPORT, APP],
      options: [PAGE, SPACE, REPORT, APP],
    },
    {
      key: 'hosting',
      label: HOSTING_LABEL,
      values: (row) => (row.app ? [hostingOf(row.app)] : []),
      display: hostingWord,
      order: HOSTING,
    },
    {
      key: 'type',
      label: 'Type',
      values: (row) => (row.app ? [appType(row.app)] : []),
      order: APP_TYPES,
    },
    {
      key: 'tags',
      label: 'My labels',
      values: (row) => row.my_tags ?? [],
      multi: true,
      match: tagMatch?.match ?? 'all',
      onMatchChange: tagMatch?.onMatchChange,
      matchLabel: 'Show artifacts with',
    },
    {
      key: 'state',
      label: 'Status',
      values: (row) =>
        row.app
          ? appStatusValues(row.app)
          : row.status === 'final'
            ? [FINAL]
            : row.status === 'draft'
              ? [DRAFT]
              : [],
      order: [DRAFT, FINAL, ...APP_STATES],
      options: [DRAFT, FINAL],
    },
    {
      key: 'data',
      label: 'Data',
      values: (row) =>
        row.app ? [] : [row.data_mode && row.data_mode !== 'none' ? LIVE_DATA : STATIC_DATA],
      order: [LIVE_DATA, STATIC_DATA],
      options: [LIVE_DATA, STATIC_DATA],
    },
    {
      key: 'owner',
      label: 'Owner',
      values: (row) => [ownerName(row, me, readable)],
      order: [YOU],
    },
    {
      key: 'agent',
      label: 'Agent',
      values: (row) => (row.created_by_agent_name ? [row.created_by_agent_name] : []),
    },
    {
      key: 'origin',
      label: 'Origin',
      values: (row) => [row.origin ?? 'person'],
      display: originLabel,
      single: true,
    },
    {
      key: 'space',
      label: 'In space',
      values: (row) => {
        if (row.is_space && row.title) spaceTitles.set(row.id, row.title)
        return (row.spaces ?? []).map((space) => {
          spaceTitles.set(space.id, space.title)
          return space.id
        })
      },
      display: (id) => spaceTitles.get(id) ?? id,
      single: true,
    },
    {
      key: 'topic',
      label: 'Tags',
      values: (row) => row.all_topics ?? [],
      multi: true,
      match: tagMatch?.topicMatch ?? 'any',
      onMatchChange: tagMatch?.onTopicMatchChange,
      matchLabel: 'Show artifacts with',
    },
    {
      key: 'access',
      label: 'Access',
      values: (row) => {
        const label = accessShort(row)
        return label ? [label] : []
      },
      order: ACCESS,
      options: ACCESS,
    },
    {
      key: 'edited',
      label: 'Edited',
      values: (row) => editedBuckets(row.effective_updated_at ?? row.updated_at, now),
      order: EDITED,
      options: EDITED,
      single: true,
    },
    {
      key: 'comments',
      label: 'Comments',
      values: (row) =>
        row.app ? [] : [(row.open_comments ?? 0) > 0 ? 'Has open comments' : 'No open comments'],
      order: COMMENTS,
      options: COMMENTS,
    },
  ]
  return facets.filter(
    (f) => !(place === 'mine' && f.key === 'owner') && !(place === 'trash' && f.key === 'state'),
  )
}

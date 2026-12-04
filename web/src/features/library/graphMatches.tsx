import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { pluralLabel, subjectName, typeLabel, type GraphSubject } from './knowledge'
import type { AccessBlock, Entry, RowPage, SectionInfo } from './types'
import { pluralize } from '../../patterns/pluralize'
import { currentBrand } from '../../brand'

export const GRAPH_SECTION_KEY = 'graph_subject'
const MIN_TERM = 2
const SHOWN = 8
const FIRST_TYPES = ['person', 'client']

export const GRAPH_SECTION: SectionInfo = {
  key: GRAPH_SECTION_KEY,
  tab: 'knowledge',
  label: 'Found in documents',
  kind: 'graph_subject',
  glyph: 'group',
  get hint() {
    return `People, clients and projects ${currentBrand().full} found in your files.`
  },
  band_link: null,
}

const typeRank = (subject: GraphSubject) => {
  const at = FIRST_TYPES.indexOf(subject.type)
  return at < 0 ? FIRST_TYPES.length : at
}

export function rankGraphMatches(term: string, subjects: readonly GraphSubject[]): GraphSubject[] {
  const wanted = term.trim().toLowerCase()
  const exact = (subject: GraphSubject) => (subjectName(subject).toLowerCase() === wanted ? 0 : 1)
  return [...subjects]
    .sort(
      (a, b) =>
        exact(a) - exact(b) ||
        typeRank(a) - typeRank(b) ||
        (b.claim_count ?? 0) - (a.claim_count ?? 0) ||
        subjectName(a).localeCompare(subjectName(b)),
    )
    .slice(0, SHOWN)
}

export function useGraphMatches(api: ApiClient, term: string, enabled: boolean) {
  const q = term.trim()
  return useQuery({
    queryKey: ['library', 'graph-matches', q] as const,
    queryFn: async () => {
      const found = (await unwrap(
        api.POST('/api/graph/search', { body: { q, limit: 20, include_claims: 0 } }),
      )) as { subjects?: GraphSubject[] }
      return rankGraphMatches(q, found.subjects ?? [])
    },
    enabled: enabled && q.length >= MIN_TERM,
    retry: false,
    staleTime: 60_000,
  })
}

const BLANK_PAGE = {
  added_iso: null,
  children_hidden: 0,
  file_count: 0,
  file_format: '',
  file_id: '',
  file_kind: '',
  file_name: '',
  format_keys: [],
  glyph: 'group',
  ingest_label: '',
  is_folder: false,
  marketplace_builtin: false,
  marketplace_key: '',
  marketplace_label: '',
  meta_text: '',
  origin: '',
  origin_label: '',
  own_description: '',
  owner_label: '',
  ownership: 'org',
  parent_id: '',
  publisher_kind: '',
  requirement: '',
  requirement_label: '',
  share_type: null,
  shareable: false,
  slug: '',
  stack_action: '',
  stack_locked: false,
  stack_pill: '',
  stack_state: '',
  stack_title: '',
  stack_undo: '',
  status_label: '',
  tab: 'knowledge',
  tags: [],
  trust_level: '',
  try_asking: '',
}

const mentions = (count: number) => pluralize(count, 'mention')

export function graphEntries(subjects: readonly GraphSubject[], term: string): Entry[] {
  return subjects.map((subject) => {
    const name = subjectName(subject)
    const count = subject.claim_count ?? 0
    return {
      key: `${GRAPH_SECTION_KEY}:${subject.id}`,
      id: subject.id,
      kind: GRAPH_SECTION_KEY,
      name,
      description: [typeLabel(subject.type), count > 0 ? mentions(count) : '']
        .filter(Boolean)
        .join(' · '),
      detailPath: `/library?map=open&entity=${encodeURIComponent(subject.id)}`,
      page: {
        ...BLANK_PAGE,
        glyph: subject.type === 'person' ? 'group' : 'bulb',
        match_terms: term,
        type_key: subject.type,
        type_label: pluralLabel(subject.type, 1),
      } as unknown as RowPage,
      access: {} as AccessBlock,
      connection: null,
      section: GRAPH_SECTION,
      usedBy: null,
    }
  })
}

export const isGraphEntry = (entry: Entry) => entry.section.key === GRAPH_SECTION_KEY

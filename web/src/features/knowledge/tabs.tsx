import { useRouter } from '@tanstack/react-router'
import { KnowledgeHelp } from './KnowledgeHelp'
import type { Bootstrap } from '../../bootstrap'
import { stringifySearch } from '../../searchParams'
import { currentBrand } from '../../brand'

export type KnowledgeTabId =
  | 'all'
  | 'topics'
  | 'definitions'
  | 'decisions'
  | 'memory'
  | 'data'
  | 'documents'

export const KNOWLEDGE_PATH = '/knowledge'

const LIBRARY_TABS: Partial<Record<KnowledgeTabId, string>> = {
  data: '/library?view=data',
  documents: '/library?view=files',
}

export const knowledgePath = (tab: KnowledgeTabId) =>
  LIBRARY_TABS[tab] ?? `${KNOWLEDGE_PATH}/${tab}`

export type KnowledgePage =
  | 'all'
  | 'topics'
  | 'definitions'
  | 'answers'
  | 'models'
  | 'decisions'
  | 'memory'
  | 'review'
  | 'map'
  | 'data'
  | 'documents'

const pageHeaders = (
  brand: string,
): Record<KnowledgePage, { title: string; subtitle: string }> => ({
  all: { title: 'All knowledge', subtitle: 'Every definition, decision and learned item.' },
  topics: { title: 'Topics', subtitle: 'One page per business idea.' },
  definitions: { title: 'Semantic layer', subtitle: 'What each metric and term means.' },
  answers: {
    title: 'Certified queries',
    subtitle: 'Checked questions agents answer the same way every time.',
  },
  models: { title: 'Semantic models', subtitle: 'How tables turn into metrics.' },
  decisions: { title: 'Decisions', subtitle: 'What was agreed. Agents follow these first.' },
  memory: { title: 'Company memory', subtitle: `What ${brand} picked up from conversations.` },
  review: { title: 'Needs review', subtitle: 'What is waiting on you.' },
  map: {
    title: 'Map',
    subtitle: 'People, clients, metrics and tables found in your sources, and how they connect.',
  },
  data: { title: 'Data packages', subtitle: `Tables ${brand} can query.` },
  documents: { title: 'Documents', subtitle: `Folders and files ${brand} reads.` },
})

export function knowledgeHeader(page: KnowledgePage) {
  return {
    ...pageHeaders(currentBrand().full)[page],
    help: <KnowledgeHelp />,
  }
}

export const KNOWLEDGE_HEADER = {
  title: 'Everything',
  get subtitle() {
    return `Every topic, definition, decision and memory item, and the data and documents ${currentBrand().full} reads.`
  },
  back: { href: KNOWLEDGE_PATH, label: 'Brain' },
  help: <KnowledgeHelp />,
}

const TABS: readonly { id: KnowledgeTabId; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'topics', label: 'Topics' },
  { id: 'definitions', label: 'Semantic layer' },
  { id: 'decisions', label: 'Decisions' },
  { id: 'memory', label: 'Company memory' },
  { id: 'data', label: 'Data' },
  { id: 'documents', label: 'Documents' },
]

export const knowledgeOn = (bootstrap?: Pick<Bootstrap, 'switches'>): boolean =>
  bootstrap?.switches?.knowledge === true

export function useKnowledge(): boolean {
  const context = useRouter().options.context as { bootstrap?: Bootstrap } | undefined
  return knowledgeOn(context?.bootstrap)
}

export const decisionsAvailable = (bootstrap?: Pick<Bootstrap, 'switches'>): boolean =>
  bootstrap?.switches?.company_decisions !== false

export function knowledgeTabs(bootstrap?: Pick<Bootstrap, 'switches'>): readonly KnowledgeTabId[] {
  return TABS.map((tab) => tab.id).filter(
    (id) => id !== 'decisions' || decisionsAvailable(bootstrap),
  )
}

export function knowledgeTabHref(tab: KnowledgeTabId, q?: string): string {
  const term = q?.trim()
  const path = knowledgePath(tab)
  return term
    ? `${path}${path.includes('?') ? '&' : '?'}${stringifySearch({ q: term }).slice(1)}`
    : path
}

const BACK_TARGETS = {
  decisions: { href: knowledgePath('decisions'), label: 'Decisions' },
  definitions: { href: knowledgePath('definitions'), label: 'Semantic layer' },
  models: { href: `${knowledgePath('definitions')}?kind=Model`, label: 'Semantic models' },
} as const

export function useKnowledgeBack(
  tab: keyof typeof BACK_TARGETS,
  fallback: string,
  fallbackLabel?: string,
) {
  const on = useKnowledge()
  const { href, label } = BACK_TARGETS[tab]
  return {
    href: on ? href : fallback,
    label: on ? label : (fallbackLabel ?? label),
  }
}

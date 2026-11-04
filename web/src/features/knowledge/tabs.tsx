import { useRouter, useSearch } from '@tanstack/react-router'
import { KnowledgeHelp } from './KnowledgeHelp'
import type { IndexViewsModel } from '../../patterns'
import type { Bootstrap } from '../../bootstrap'
import { useKnowledgeMatches, useKnowledgeNeeds } from './needsYou'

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

const PAGE_HEADERS: Record<KnowledgePage, { title: string; subtitle: string }> = {
  all: {
    title: 'Browse everything',
    subtitle:
      'Every definition, decision and learned item in one list. Filter by kind, subject or status.',
  },
  topics: {
    title: 'Topics',
    subtitle: 'One page per business idea: what it means, what was decided and the data behind it.',
  },
  definitions: {
    title: 'Definitions',
    subtitle: 'Metrics and glossary terms: what each number and word means.',
  },
  answers: {
    title: 'Ready answers',
    subtitle:
      'Checked questions with a certified query, so agents answer them the same way every time.',
  },
  models: {
    title: 'Semantic models',
    subtitle:
      'How tables turn into metrics: the entities, dimensions and metrics each model defines.',
  },
  decisions: {
    title: 'Decisions',
    subtitle: 'What deciders agreed. Agents follow agreed decisions over anything they learned.',
  },
  memory: {
    title: 'Learned',
    subtitle: 'What Agnes picked up from conversations, and who each item applies to.',
  },
  review: {
    title: 'Needs review',
    subtitle: 'What is waiting on you in the subjects you curate or decide for.',
  },
  map: {
    title: 'Map',
    subtitle: 'Topics and the data they use. Pick one to open it.',
  },
  data: { title: 'Data', subtitle: 'Tables and data packages Agnes can query.' },
  documents: { title: 'Documents', subtitle: 'Folders and files Agnes reads.' },
}

export function knowledgeHeader(page: KnowledgePage) {
  return {
    ...PAGE_HEADERS[page],
    back: { href: KNOWLEDGE_PATH, label: 'Knowledge' },
    help: <KnowledgeHelp />,
  }
}

export const KNOWLEDGE_HEADER = {
  title: 'Everything',
  subtitle:
    'Every topic, definition, decision and memory item, and the data and documents Agnes reads.',
  back: { href: KNOWLEDGE_PATH, label: 'Knowledge' },
  help: <KnowledgeHelp />,
}

const TABS: readonly { id: KnowledgeTabId; label: string }[] = [
  { id: 'all', label: 'All' },
  { id: 'topics', label: 'Topics' },
  { id: 'definitions', label: 'Definitions' },
  { id: 'decisions', label: 'Decisions' },
  { id: 'memory', label: 'Memory' },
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
  return term ? `${path}${path.includes('?') ? '&' : '?'}q=${encodeURIComponent(term)}` : path
}

export function useKnowledgeViews(active: KnowledgeTabId): IndexViewsModel {
  const router = useRouter()
  const context = router.options.context as { bootstrap?: Bootstrap } | undefined
  const shown = knowledgeTabs(context?.bootstrap)
  const q = (useSearch({ strict: false }) as { q?: string }).q
  const needs = useKnowledgeNeeds()
  const matches = useKnowledgeMatches(q ?? '')
  const counts = matches ?? needs
  return {
    tabs: TABS.filter((tab) => shown.includes(tab.id)).map(
      (
        tab,
      ): {
        id: string
        label: string
        href: string
        count: number | undefined
      } => ({
        id: tab.id,
        label: tab.label,
        href: knowledgeTabHref(tab.id, q),
        count: (counts[tab.id] ?? 0) > 0 ? counts[tab.id] : undefined,
      }),
    ),
    activeId: active,
    onSelect: (id) => void router.navigate({ href: knowledgeTabHref(id as KnowledgeTabId, q) }),
  }
}

export function useKnowledgeBack(
  tab: 'decisions' | 'definitions',
  fallback: string,
  fallbackLabel?: string,
) {
  const on = useKnowledge()
  const label = tab === 'decisions' ? 'Decisions' : 'Definitions'
  return {
    href: on ? knowledgePath(tab) : fallback,
    label: on ? label : (fallbackLabel ?? label),
  }
}

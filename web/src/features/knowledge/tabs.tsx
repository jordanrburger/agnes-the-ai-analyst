import { useRouter, useSearch } from '@tanstack/react-router'
import type { IndexViewsModel } from '../../patterns'
import type { Bootstrap } from '../../bootstrap'
import { useKnowledgeMatches, useKnowledgeNeeds } from './needsYou'

export type KnowledgeTabId = 'definitions' | 'decisions' | 'memory'

export const KNOWLEDGE_PATH = '/knowledge'

export const knowledgePath = (tab: KnowledgeTabId) => `${KNOWLEDGE_PATH}/${tab}`

export const KNOWLEDGE_HEADER = {
  title: 'Everything in Knowledge',
  subtitle: 'Every definition, decision and memory item, by kind.',
  back: { href: KNOWLEDGE_PATH, label: 'Knowledge' },
} as const

const SOURCES_TAB = { id: 'sources', label: 'Data and documents', href: '/library' } as const

const TABS: readonly { id: KnowledgeTabId; label: string }[] = [
  { id: 'definitions', label: 'Definitions' },
  { id: 'decisions', label: 'Decisions' },
  { id: 'memory', label: 'Memory' },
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
  return term ? `${knowledgePath(tab)}?q=${encodeURIComponent(term)}` : knowledgePath(tab)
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
    tabs: TABS.filter((tab) => shown.includes(tab.id))
      .map(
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
      )
      .concat([{ ...SOURCES_TAB, count: undefined }]),
    activeId: active,
    onSelect: (id) =>
      void router.navigate({
        href: id === SOURCES_TAB.id ? SOURCES_TAB.href : knowledgeTabHref(id as KnowledgeTabId, q),
      }),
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

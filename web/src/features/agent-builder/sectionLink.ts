import { createContext, useContext } from 'react'

export const sectionId = (key: string) => `agent-builder-section-${key}`

export const CORE_SECTIONS = ['identity', 'knowledge', 'capabilities', 'schedules'] as const

export const SectionLinkContext = createContext<string | null>(null)

export const linkedSection = (section: string | undefined): string | null =>
  section && section !== 'identity' ? section : null

export function useSectionLink(key: string) {
  const linked = useContext(SectionLinkContext)
  return { id: sectionId(key), defaultOpen: linked ? linked === key : key === 'identity' }
}

export const isCoreSection = (key: string): boolean => CORE_SECTIONS.some((core) => core === key)

import { createContext, useContext, useState } from 'react'

export const sectionId = (key: string) => `agent-builder-section-${key}`

export const CORE_SECTIONS = ['identity', 'knowledge', 'capabilities', 'schedules'] as const

export const PANEL_SECTIONS: readonly string[] = ['knowledge', 'capabilities', 'schedules', 'runs']

export const SectionLinkContext = createContext<string | null>(null)

export const linkedSection = (section: string | undefined): string | null =>
  section && section !== 'identity' ? section : null

const openFor = (key: string, linked: string | null, forced: boolean) =>
  forced || (linked ? linked === key : key === 'identity')

export function useSectionLink(key: string, forced = false) {
  const linked = useContext(SectionLinkContext)
  const [open, setOpen] = useState(() => openFor(key, linked, forced))
  const [seen, setSeen] = useState({ linked, forced })
  if (seen.linked !== linked || seen.forced !== forced) {
    setSeen({ linked, forced })
    setOpen(openFor(key, linked, forced))
  }
  return { id: sectionId(key), open, onOpenChange: setOpen }
}

export const isCoreSection = (key: string): boolean => CORE_SECTIONS.some((core) => core === key)

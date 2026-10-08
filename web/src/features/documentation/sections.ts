import type { DocumentationEntry } from './types'

export function groupBySection(pages: DocumentationEntry[]): [string, DocumentationEntry[]][] {
  const bySection = new Map<string, DocumentationEntry[]>()
  for (const page of pages) {
    const group = bySection.get(page.section)
    if (group) group.push(page)
    else bySection.set(page.section, [page])
  }
  return Array.from(bySection.entries())
}

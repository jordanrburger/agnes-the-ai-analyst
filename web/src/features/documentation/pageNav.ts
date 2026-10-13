import type { ProseNav } from '../../patterns/ProseView'
import { groupBySection } from './sections'
import type { DocumentationEntry } from './types'

export function pageNav(pages: DocumentationEntry[], currentSlug: string): ProseNav {
  return {
    label: 'Documentation pages',
    groups: [
      { items: [{ href: '/documentation', label: 'All documentation' }] },
      ...groupBySection(pages).map(([section, entries]) => ({
        heading: section,
        items: entries.map((entry) => ({
          href: `/documentation/${entry.slug}`,
          label: entry.title,
          current: entry.slug === currentSlug,
        })),
      })),
    ],
  }
}

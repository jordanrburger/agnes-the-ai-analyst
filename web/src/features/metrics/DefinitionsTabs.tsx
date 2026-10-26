import { SectionTabs } from '../../patterns'
import { useLookNext } from '../../patterns/look'

export type DefinitionsTabId = 'models' | 'metrics' | 'glossary' | 'certified'

const TABS: readonly { id: DefinitionsTabId; label: string; href: string }[] = [
  { id: 'models', label: 'Semantic models', href: '/semantic-layer' },
  { id: 'metrics', label: 'All metrics', href: '/metric-catalog' },
  { id: 'glossary', label: 'All glossary', href: '/semantic-layer?tab=all_glossary' },
  { id: 'certified', label: 'Certified queries', href: '/certified-queries' },
]

export function DefinitionsTabs({ active }: { active: DefinitionsTabId }) {
  const next = useLookNext()
  return (
    <SectionTabs
      items={TABS.map((tab) => ({
        label: next && tab.id === 'glossary' ? 'All terms' : tab.label,
        href: tab.href,
        active: tab.id === active,
      }))}
    />
  )
}

import { SectionTabs } from '../../patterns'

export type DefinitionsTabId = 'models' | 'metrics' | 'glossary' | 'certified'

const TABS: readonly { id: DefinitionsTabId; label: string; href: string }[] = [
  { id: 'models', label: 'Semantic models', href: '/semantic-layer' },
  { id: 'metrics', label: 'Metrics', href: '/metric-catalog' },
  { id: 'glossary', label: 'Glossary', href: '/semantic-layer?tab=all_glossary' },
  { id: 'certified', label: 'Certified queries', href: '/certified-queries' },
]

export function DefinitionsTabs({ active }: { active: DefinitionsTabId }) {
  return (
    <SectionTabs
      items={TABS.map((tab) => ({ label: tab.label, href: tab.href, active: tab.id === active }))}
    />
  )
}

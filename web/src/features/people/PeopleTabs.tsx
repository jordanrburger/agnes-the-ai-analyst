import { useNavigate } from '@tanstack/react-router'
import { SectionTabs, type SectionTab } from '../../patterns'

export type PeopleTab = 'people' | 'units' | 'reporting-lines'

export const REPORTING_LINES_PATH = '/people/reporting-lines'

const TABS: readonly { id: PeopleTab; label: string; href: string }[] = [
  { id: 'people', label: 'People', href: '/people' },
  { id: 'units', label: 'Units', href: '/people/units' },
  { id: 'reporting-lines', label: 'Reporting lines', href: REPORTING_LINES_PATH },
]

export function PeopleTabs({ active }: { active: PeopleTab }) {
  const navigate = useNavigate()
  const items: SectionTab[] = TABS.map((tab) => ({
    label: tab.label,
    href: tab.href,
    active: tab.id === active,
  }))
  return <SectionTabs items={items} onSelect={(tab) => void navigate({ href: tab.href })} />
}

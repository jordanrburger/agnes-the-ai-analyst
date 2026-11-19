import { useNavigate } from '@tanstack/react-router'
import { SectionTabs, type SectionTab } from '../../patterns'

export type PeopleTab = 'reporting-lines' | 'people' | 'units'

export const REPORTING_LINES_PATH = '/people'

export const PEOPLE_LIST_PATH = '/people/list'

const TABS: readonly { id: PeopleTab; label: string; href: string }[] = [
  { id: 'reporting-lines', label: 'Reporting lines', href: REPORTING_LINES_PATH },
  { id: 'people', label: 'People', href: PEOPLE_LIST_PATH },
  { id: 'units', label: 'Units', href: '/people/units' },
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

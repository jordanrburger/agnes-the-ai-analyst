import { useNavigate } from '@tanstack/react-router'
import { SectionTabs, type SectionTab } from '../../patterns'
import {
  PEOPLE_VIEW_IDS,
  PEOPLE_VIEW_LABELS,
  peopleHref,
  writeStoredView,
  type PeopleSearch,
  type PeopleViewId,
} from './peopleView'

export function PeopleTabs({ active, search }: { active: PeopleViewId; search: PeopleSearch }) {
  const navigate = useNavigate()
  const items: SectionTab[] = PEOPLE_VIEW_IDS.map((view) => ({
    label: PEOPLE_VIEW_LABELS[view],
    href: peopleHref(search, view),
    active: view === active,
  }))
  return (
    <SectionTabs
      items={items}
      onSelect={(tab) => {
        const view = PEOPLE_VIEW_IDS.find((id) => peopleHref(search, id) === tab.href)
        if (view) writeStoredView(view)
        void navigate({ href: tab.href, resetScroll: false })
      }}
    />
  )
}

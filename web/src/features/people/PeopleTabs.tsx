import { useNavigate } from '@tanstack/react-router'
import { SectionTabs, type SectionTab } from '../../patterns'
import {
  PEOPLE_TAB_IDS,
  PEOPLE_TAB_LABELS,
  PEOPLE_TAB_VIEW,
  peopleTabHref,
  peopleTabOf,
} from './peopleScope'
import { writeStoredView, type PeopleSearch, type PeopleViewId } from './peopleView'

export function PeopleTabs({
  view,
  search,
  isAdmin,
  noUnitOfMine = false,
}: {
  view: PeopleViewId
  search: PeopleSearch
  isAdmin: boolean
  noUnitOfMine?: boolean
}) {
  const navigate = useNavigate()
  const active = peopleTabOf(search, view, isAdmin)
  const tabs = PEOPLE_TAB_IDS.map((id) => ({
    id,
    href: peopleTabHref(search, id, isAdmin, noUnitOfMine),
  }))
  const items: SectionTab[] = tabs.map((tab) => ({
    label: PEOPLE_TAB_LABELS[tab.id],
    href: tab.href,
    active: tab.id === active,
  }))
  return (
    <SectionTabs
      items={items}
      onSelect={(picked) => {
        const tab = tabs.find((item) => item.href === picked.href)
        if (tab) writeStoredView(PEOPLE_TAB_VIEW[tab.id])
        void navigate({ href: picked.href, resetScroll: false })
      }}
    />
  )
}

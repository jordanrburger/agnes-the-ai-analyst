import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import type { RefObject } from 'react'
import { peopleApi, unitsKey } from './api'
import { GroupsKey } from './GroupsKey'
import { PeopleDisplay } from './PeopleDisplay'
import { PeopleFind } from './PeopleFind'
import { PeopleTabs } from './PeopleTabs'
import { leavingTeam, peopleTabOf } from './peopleScope'
import { peopleHref, type PeopleSearch, type PeopleViewId } from './peopleView'
import type { GroupsLayer } from './useGroupsLayer'

export function PeopleToolbar({
  view,
  search,
  isAdmin,
  layer,
  hovered,
  onHover,
  onFindPerson,
  onGroup,
  searchRef,
  noUnitOfMine,
}: {
  view: PeopleViewId
  search: PeopleSearch
  isAdmin: boolean
  noUnitOfMine?: boolean
  layer: GroupsLayer
  searchRef: RefObject<HTMLInputElement | null>
  hovered?: string
  onHover?: (id: string | undefined) => void
  onFindPerson: (email: string) => void
  onGroup: (id: string, label: string) => void
}) {
  const navigate = useNavigate()
  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units })
  const tab = peopleTabOf(search, view, isAdmin)
  const go = (next: PeopleSearch) =>
    void navigate({
      href: peopleHref({ ...search, ...next }, view),
      replace: true,
      resetScroll: false,
    })
  return (
    <>
      <PeopleTabs view={view} search={search} isAdmin={isAdmin} noUnitOfMine={noUnitOfMine} />
      <div className="index-toolbar">
        <PeopleFind
          q={search.q}
          people={view === 'chart'}
          units={units.data?.units ?? []}
          inputRef={searchRef}
          onQuery={(q) => go({ q: q || undefined })}
          onPerson={(email) => onFindPerson(email)}
          onUnit={(unit) => go({ who: 'unit', unit, q: undefined, ...leavingTeam(search) })}
          onGroup={onGroup}
        />
        <PeopleDisplay
          tab={tab}
          search={search}
          isAdmin={isAdmin}
          units={units.data?.units ?? []}
          layer={layer}
          onChange={(next) => go(tab === 'tree' ? { ...next, shape: 'tree' } : next)}
        />
        {layer.active && tab !== 'team' && (
          <GroupsKey layer={layer} hovered={hovered} onHover={onHover} />
        )}
      </div>
    </>
  )
}

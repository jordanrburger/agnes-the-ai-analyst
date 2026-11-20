import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { peopleApi, unitsKey } from './api'
import { PeopleFind } from './PeopleFind'
import { PeopleHighlightMenu } from './PeopleHighlightMenu'
import { PeopleTabs } from './PeopleTabs'
import { PeopleWhoMenu } from './PeopleWhoMenu'
import { peopleHref, type PeopleSearch, type PeopleViewId } from './peopleView'

export function PeopleToolbar({
  view,
  search,
  isAdmin,
  onFindPerson,
  onGroup,
}: {
  view: PeopleViewId
  search: PeopleSearch
  isAdmin: boolean
  onFindPerson: (email: string) => void
  onGroup: (id: string) => void
}) {
  const navigate = useNavigate()
  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units })
  const go = (next: PeopleSearch) =>
    void navigate({
      href: peopleHref({ ...search, ...next }, view),
      replace: true,
      resetScroll: false,
    })
  return (
    <>
      <PeopleTabs active={view} search={search} />
      <div className="index-toolbar">
        <PeopleFind
          q={search.q}
          people={view === 'chart'}
          units={units.data?.units ?? []}
          onQuery={(q) => go({ q: q || undefined })}
          onPerson={(email) => onFindPerson(email)}
          onUnit={(unit) => go({ who: 'unit', unit, q: undefined })}
          onGroup={onGroup}
        />
        <PeopleWhoMenu
          search={search}
          units={units.data?.units ?? []}
          outsideOption={view === 'list'}
          onChange={(next) => go(next)}
        />
        <PeopleHighlightMenu
          value={search.hl}
          isAdmin={isAdmin}
          onChange={(hl) => go({ hl, groups: hl === 'groups' ? search.groups : undefined })}
        />
      </div>
    </>
  )
}

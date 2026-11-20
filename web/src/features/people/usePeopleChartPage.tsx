import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import {
  FacetFilter,
  ViewTabs,
  type FacetSelection,
  type IndexPageBase,
  type IndexPageSections,
} from '../../patterns'
import { peopleApi, unitsKey } from './api'
import { DEFAULT_LEVELS } from './chartLevels'
import { GROUPS_PATH, personHref, unitParam } from './model'
import { PEOPLE_VIEWS, peopleFacets } from './PeopleIndex'
import { PeopleTabs } from './PeopleTabs'
import { chartHelp, viewHint } from './viewHelp'
import { usePeopleAside } from './PersonPanel'
import { ReportingTree } from './ReportingTree'
import { personId } from './useReportingLines'
import {
  NOT_IN_DIRECTORY_PARAM,
  PEOPLE_GROUPS,
  agentPanelHref,
  agentsShown,
  peopleHref,
  personPanelHref,
  unitPanelHref,
  type PeopleSearch,
} from './peopleView'

export const NEEDS_FIXING = 'Needs fixing'

export function usePeopleChartPage({
  search,
  email,
  isAdmin,
}: {
  search: PeopleSearch
  email: string | null | undefined
  isAdmin: boolean
}): IndexPageBase & IndexPageSections {
  const navigate = useNavigate()
  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units })
  const go = (next: PeopleSearch, push = false) =>
    void navigate({
      href: peopleHref({ ...search, ...next }, 'chart'),
      replace: !push,
      resetScroll: false,
    })
  const group = search.group === 'needs_fixing' && !isAdmin ? undefined : search.group
  const afterAgents = PEOPLE_VIEWS.findIndex((view) => view.id === 'agents') + 1
  const views = [
    ...PEOPLE_VIEWS.slice(0, afterAgents),
    { id: 'access_group' as const, label: 'Group' },
    ...PEOPLE_VIEWS.slice(afterAgents),
    ...(isAdmin ? [{ id: 'needs_fixing' as const, label: NEEDS_FIXING }] : []),
  ]
  const groupHref = (id: string) =>
    peopleHref({ ...search, group: PEOPLE_GROUPS.find((value) => value === id) }, 'chart')
  const unitFacet = peopleFacets(units.data?.units ?? [], { ...search, agents: false })
    .list.filter((facet) => facet.key === 'unit')
    .map((facet) => ({
      ...facet,
      options: facet.options?.filter((option) => option !== NOT_IN_DIRECTORY_PARAM),
    }))
  const selection: FacetSelection = search.unit ? { unit: [search.unit] } : {}
  const openPerson = (picked: string | undefined) =>
    void navigate({
      href: personPanelHref(search, 'chart', picked),
      replace: picked === undefined,
      resetScroll: false,
    })
  const openAgent = (picked: string | undefined) =>
    void navigate({
      href: agentPanelHref(search, 'chart', picked),
      replace: picked === undefined,
      resetScroll: false,
    })
  const openUnit = (picked: string | undefined) =>
    void navigate({
      href: unitPanelHref(search, 'chart', picked),
      replace: true,
      resetScroll: false,
    })
  const aside = usePeopleAside({
    email: search.person,
    agent: search.agent,
    unit: search.unit_panel,
    isAdmin,
    onClose: () => openPerson(undefined),
    onPick: openPerson,
    onPickAgent: openAgent,
    onPickUnit: openUnit,
    onFilterUnit: (picked) => go({ unit: picked, unit_panel: undefined }),
    onStartChart: (picked) => go({ from: picked, focus: undefined, person: undefined }, true),
    unitHref: (path) => unitPanelHref(search, 'chart', unitParam(path)),
  })
  const selected = search.person
    ? personId(search.person)
    : search.agent
      ? `agent:${search.agent}`
      : undefined
  return {
    header: {
      title: 'People',
      menu: [{ label: 'Groups', href: GROUPS_PATH }],
      subtitle:
        'Who reports to whom, from one person down. An agent sits under the person who answers for it and may lead agents and a unit of its own; nobody reports to an agent.',
    },
    secondaryAction: email ? { label: 'My card', href: personHref(email) } : undefined,
    tabs: <PeopleTabs active="chart" search={search} />,
    aside,
    sections: (
      <ReportingTree
        views={
          <ViewTabs
            views={views.map((view) => ({
              id: view.id,
              label: view.label,
              href: groupHref(view.id),
              hint: viewHint(view.id),
            }))}
            activeId={group ?? 'everyone'}
            description={chartHelp(group ?? 'everyone', Boolean(search.from))}
            onSelect={(id) => go({ group: PEOPLE_GROUPS.find((value) => value === id) })}
          />
        }
        show={
          agentsShown(search) || group === 'agents' || group === 'coverage' ? 'agents' : 'people'
        }
        group={group}
        accessGroup={search.access_group}
        unit={search.unit}
        filter={
          <FacetFilter
            label="Filter people"
            facets={unitFacet}
            rows={[]}
            selection={selection}
            onChange={(next) => go({ unit: next.unit?.[0] ?? undefined })}
          />
        }
        onAgents={(shown) =>
          go(
            shown
              ? { agents: undefined }
              : { agents: false, group: group === 'agents' ? undefined : group },
          )
        }
        selected={selected}
        onOpenPerson={openPerson}
        onOpenAgent={openAgent}
        onClearGroup={() => go({ group: undefined, access_group: undefined })}
        onAccessGroup={(id) => go({ group: 'access_group', access_group: id })}
        levels={search.levels ?? DEFAULT_LEVELS}
        from={search.from}
        focus={search.focus}
        viewer={email ?? undefined}
        isAdmin={isAdmin}
        onLevels={(levels) => go({ levels: levels === DEFAULT_LEVELS ? undefined : levels })}
        onResetDisplay={() => go({ levels: undefined, agents: undefined })}
        onFrom={(from) => go({ from })}
        onFocus={(focus) => go({ focus })}
        onFind={(focus) => go({ from: undefined, focus, person: focus, agent: undefined }, true)}
      />
    ),
  }
}

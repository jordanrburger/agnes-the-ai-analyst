import { useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import type { IndexPageBase, IndexPageSections } from '../../patterns'
import { OrgChartReserve } from '../../patterns/OrgChart'
import { StateView } from '../../patterns'
import { DEFAULT_LEVELS } from './chartLevels'
import { GroupsLegend } from './GroupsLegend'
import { GROUPS_PATH, personHref, unitParam } from './model'
import { PEOPLE_SUBTITLE } from './PeopleIndex'
import { PeopleToolbar } from './PeopleToolbar'
import { usePeopleAside } from './PersonPanel'
import { ReportingTree } from './ReportingTree'
import { chartScope, effectiveHighlight, includeAgents } from './peopleScope'
import { personId } from './useReportingLines'
import type { GroupsLayer } from './useGroupsLayer'
import { useMineUnit } from './useMineUnit'
import {
  agentPanelHref,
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
  layer,
  enabled,
}: {
  search: PeopleSearch
  email: string | null | undefined
  isAdmin: boolean
  layer: GroupsLayer
  enabled: boolean
}): IndexPageBase & IndexPageSections {
  const navigate = useNavigate()
  const go = (next: PeopleSearch, push = false) =>
    void navigate({
      href: peopleHref({ ...search, ...next }, 'chart'),
      replace: !push,
      resetScroll: false,
    })
  const [hovered, setHovered] = useState<string | undefined>(undefined)
  const mine = useMineUnit(email, enabled && search.who === 'mine')
  const groups = effectiveHighlight(search, isAdmin) === 'groups'
  const scope = chartScope(search, { isAdmin, mine, coloured: layer.coloured })
  const waiting = scope.waiting === true || (groups && layer.deciding)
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
    onFilterUnit: (picked) =>
      go({ who: picked ? 'unit' : undefined, unit: picked, unit_panel: undefined }),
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
      subtitle: PEOPLE_SUBTITLE,
    },
    secondaryAction: email ? { label: 'My card', href: personHref(email) } : undefined,
    tabs: (
      <PeopleToolbar
        view="chart"
        search={search}
        isAdmin={isAdmin}
        onFindPerson={(focus) =>
          go({ from: undefined, focus, person: focus, agent: undefined, q: undefined }, true)
        }
        onGroup={(id) => layer.add(id, undefined, { q: undefined })}
      />
    ),
    aside,
    beside: groups ? (
      <GroupsLegend
        layer={layer}
        label="Groups on the chart"
        hovered={hovered}
        onHover={setHovered}
      />
    ) : undefined,
    sections: waiting ? (
      <OrgChartReserve>
        <StateView state="loading" message="Loading the org chart" />
      </OrgChartReserve>
    ) : (
      <ReportingTree
        show={includeAgents(search) ? 'agents' : 'people'}
        group={scope.group}
        accessGroups={scope.accessGroups}
        unit={scope.unit}
        layer={groups ? layer : undefined}
        hovered={hovered}
        selected={selected}
        onOpenPerson={openPerson}
        onOpenAgent={openAgent}
        onClearGroup={() => go({ hl: undefined, groups: undefined })}
        onClearWho={() => go({ who: undefined, unit: undefined })}
        levels={search.levels ?? DEFAULT_LEVELS}
        from={search.from}
        focus={search.focus}
        viewer={email ?? undefined}
        isAdmin={isAdmin}
        onLevels={(levels) => go({ levels: levels === DEFAULT_LEVELS ? undefined : levels })}
        onResetDisplay={() => go({ levels: undefined })}
        onFrom={(from) => go({ from })}
        onFocus={(focus) => go({ focus })}
      />
    ),
  }
}

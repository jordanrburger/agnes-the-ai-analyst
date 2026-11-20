import { useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import type { IndexPageBase, IndexPageSections } from '../../patterns'
import { OrgChartReserve } from '../../patterns/OrgChart'
import { StateView } from '../../patterns'
import { DEFAULT_LEVELS } from './chartLevels'
import { GROUPS_PATH, personHref, unitParam } from './model'
import { PeopleToolbar } from './PeopleToolbar'
import { usePeopleAside } from './PersonPanel'
import { ReportingTree } from './ReportingTree'
import { chartScope, includeAgents } from './peopleScope'
import { personId } from './useReportingLines'
import { useGroupsLayer } from './useGroupsLayer'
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
}: {
  search: PeopleSearch
  email: string | null | undefined
  isAdmin: boolean
}): IndexPageBase & IndexPageSections {
  const navigate = useNavigate()
  const go = (next: PeopleSearch, push = false) =>
    void navigate({
      href: peopleHref({ ...search, ...next }, 'chart'),
      replace: !push,
      resetScroll: false,
    })
  const [hovered, setHovered] = useState<string | undefined>(undefined)
  const mine = useMineUnit(email, search.who === 'mine')
  const layer = useGroupsLayer({
    enabled: search.hl === 'groups',
    search,
    email,
    onChange: (groups) => go({ groups }),
  })
  const scope = chartScope(search, { isAdmin, mine, coloured: layer.coloured })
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
      subtitle:
        'Who reports to whom, from one person down. An agent sits under the person who answers for it and may lead agents and a unit of its own; nobody reports to an agent.',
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
      />
    ),
    aside,
    sections: scope.waiting ? (
      <OrgChartReserve>
        <StateView state="loading" message="Loading the org chart" />
      </OrgChartReserve>
    ) : (
      <ReportingTree
        show={includeAgents(search) ? 'agents' : 'people'}
        group={scope.group}
        accessGroups={scope.accessGroups}
        unit={scope.unit}
        layer={search.hl === 'groups' ? layer : undefined}
        hovered={hovered}
        onHover={setHovered}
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

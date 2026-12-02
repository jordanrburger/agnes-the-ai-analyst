import { useNavigate } from '@tanstack/react-router'
import { useRef, useState } from 'react'
import type { IndexPageBase, IndexPageSections } from '../../patterns'
import { OrgChartReserve } from '../../patterns/OrgChart'
import { StateView } from '../../patterns'
import { DEFAULT_LEVELS } from './chartLevels'
import { GROUPS_PATH, personHref, unitParam } from './model'
import { PEOPLE_SUBTITLE } from './PeopleIndex'
import { PeopleToolbar } from './PeopleToolbar'
import { usePeopleAside } from './PersonPanel'
import { ReportingTree } from './ReportingTree'
import { chartScope, effectiveHighlights, includeAgents, isLit } from './peopleScope'
import { ChartShapeSwitch, TeamChart, type ChartShape } from './TeamChart'
import { personId } from './useReportingLines'
import type { GroupsLayer } from './useGroupsLayer'
import { useMineUnit } from './useMineUnit'
import {
  agentPanelHref,
  peopleHref,
  personPanelHref,
  toggleHighlight,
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
  const searchRef = useRef<HTMLInputElement | null>(null)
  const mine = useMineUnit(email, enabled && search.who === 'mine')
  const groups = isLit(search, isAdmin, 'groups')
  const lit = groups && hovered && layer.coloured.includes(hovered) ? hovered : undefined
  const scope = chartScope(search, { isAdmin, mine, coloured: layer.coloured })
  const teamShape =
    search.shape !== 'tree' &&
    !search.from &&
    search.who !== 'unit' &&
    effectiveHighlights(search, isAdmin).length === 0
  const waiting = !teamShape && (scope.waiting === true || (groups && layer.deciding))
  const pickShape = (shape: ChartShape) =>
    go(
      shape === 'tree'
        ? { shape: 'tree' }
        : {
            shape: undefined,
            from: undefined,
            hl: undefined,
            groups: undefined,
            who: search.who === 'unit' ? 'mine' : search.who,
            unit: undefined,
          },
      true,
    )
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
    onStartChart: (picked) =>
      go(
        teamShape
          ? { focus: picked, person: undefined }
          : { from: picked, focus: undefined, person: undefined },
        true,
      ),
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
        layer={layer}
        searchRef={searchRef}
        hovered={lit}
        onHover={setHovered}
        onFindPerson={(focus) =>
          go({ from: undefined, focus, person: focus, agent: undefined, q: undefined }, true)
        }
        onGroup={(id, label) => layer.add(id, label, { q: undefined })}
      />
    ),
    aside,
    searchRef,
    sections: waiting ? (
      <OrgChartReserve>
        <StateView state="loading" message="Loading the org chart" />
      </OrgChartReserve>
    ) : teamShape ? (
      <TeamChart
        focus={search.focus}
        includeAgents={includeAgents(search)}
        viewer={email ?? undefined}
        isAdmin={isAdmin}
        selected={selected}
        shape="team"
        onShape={pickShape}
        onFocus={(focus) => go({ focus }, true)}
        onOpenPerson={openPerson}
        onOpenAgent={openAgent}
      />
    ) : (
      <ReportingTree
        display={<ChartShapeSwitch shape="tree" onShape={pickShape} />}
        show={includeAgents(search) ? 'agents' : 'people'}
        groups={scope.groups}
        accessGroups={scope.accessGroups}
        unit={scope.unit}
        layer={groups ? layer : undefined}
        hovered={lit}
        selected={selected}
        onOpenPerson={openPerson}
        onOpenAgent={openAgent}
        onClearGroup={() => go({ hl: toggleHighlight(search, 'groups').hl, groups: undefined })}
        onClearWho={() => go({ who: undefined, unit: undefined })}
        levels={search.levels ?? DEFAULT_LEVELS}
        from={search.from}
        focus={search.focus}
        viewer={email ?? undefined}
        isAdmin={isAdmin}
        onFrom={(from) => go({ from })}
        onFocus={(focus) => go({ focus })}
      />
    ),
  }
}

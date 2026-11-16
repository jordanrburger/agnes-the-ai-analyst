import { useNavigate } from '@tanstack/react-router'
import { ViewTabs, type IndexPageBase, type IndexPageSections } from '../../patterns'
import { DEFAULT_LEVELS } from './chartLevels'
import { personHref } from './model'
import { PeopleTabs } from './PeopleTabs'
import { ReportingTree } from './ReportingTree'
import { agentsShown, peopleHref, type PeopleSearch } from './peopleView'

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
  const agentsHref = (agents: boolean) =>
    peopleHref({ ...search, agents: agents ? undefined : false }, 'chart')
  return {
    header: {
      title: 'People',
      subtitle:
        'Who reports to whom, from one person down. An agent sits under the person who answers for it and may lead agents and a unit of its own; nobody reports to an agent.',
    },
    secondaryAction: email ? { label: 'My card', href: personHref(email) } : undefined,
    tabs: <PeopleTabs active="chart" search={search} />,
    views: (
      <ViewTabs
        views={[
          { id: 'people', label: 'People', href: agentsHref(false) },
          { id: 'agents', label: 'People and agents', href: agentsHref(true) },
        ]}
        activeId={agentsShown(search) ? 'agents' : 'people'}
        onSelect={(id) => go({ agents: id === 'agents' ? undefined : false })}
      />
    ),
    sections: (
      <ReportingTree
        show={agentsShown(search) ? 'agents' : 'people'}
        layout="chart"
        levels={search.levels ?? DEFAULT_LEVELS}
        from={search.from}
        focus={search.focus}
        viewer={email ?? undefined}
        isAdmin={isAdmin}
        onLayout={() => undefined}
        onLevels={(levels) => go({ levels: levels === DEFAULT_LEVELS ? undefined : levels })}
        onFrom={(from) => go({ from })}
        onFocus={(focus) => go({ focus })}
        onFind={(focus) => go({ from: undefined, focus }, true)}
      />
    ),
  }
}

import { Button } from '@keboola/design'
import { useEffect, useRef } from 'react'
import { humanError } from '../../api/errorMessages'
import { AppLink, ListRow, StateView } from '../../patterns'
import { OrgChartFocus, type OrgChartFocusCard } from '../../patterns/OrgChartFocus'
import { formatNumber } from '../../patterns/numberFormat'
import {
  linesChain,
  linesMissing,
  linesName,
  personHref,
  personName,
  personStatusLabel,
  type DirectoryPerson,
  type DirectoryPersonCard,
  type LinesNode,
  type LinesTree,
} from './model'
import { DEFAULT_LEVELS } from './chartLevels'
import { chartNote, chartSub, moreLabel, Mark, nodeHref } from './orgChartNodes'
import { PersonFace } from './PeopleTable'
import { peopleHref } from './peopleView'

const PEER_LIMIT = 12

export function focusHref(
  node: Pick<LinesNode, 'id' | 'email' | 'kind'>,
  show: 'people' | 'agents',
  levels?: number,
): string {
  const focus = node.kind === 'agent' ? node.id : (node.email ?? node.id.slice('person:'.length))
  return peopleHref(
    {
      focus,
      layout: 'focus',
      ...(show === 'agents' || node.kind === 'agent' ? { agents: true as const } : {}),
      ...(levels !== undefined && levels !== DEFAULT_LEVELS && { levels }),
    },
    'chart',
  )
}

function lineCard(
  node: LinesNode,
  you: string | undefined,
  show: 'people' | 'agents',
  levels: number,
): OrgChartFocusCard {
  const name = linesName(node)
  const sub = chartSub(node)
  const note = chartNote(node, false)
  return {
    id: node.id,
    title: node.id === you ? `${name} (you)` : name,
    href: focusHref(node, show, levels),
    subtitle: sub,
    note,
    noteTone: personStatusLabel(node) ? 'warning' : undefined,
    avatar: <Mark node={node} />,
    tooltip: [name, sub, note].filter(Boolean).join(' · '),
    accent: node.kind === 'agent',
    searchText: [name, sub ?? '', note ?? ''],
  }
}

export interface ReportingFocusProps {
  tree: LinesTree
  focusId: string | undefined
  you: string | undefined
  show: 'people' | 'agents'
  levels: number
  loading: ReadonlySet<string>
  failed: ReadonlyMap<string, unknown>
  onLoadAll: (node: Pick<LinesNode, 'id'>) => void
  rootsMissing: number
  rootsLoading: boolean
  rootsError: unknown
  onMoreRoots: () => void
}

function RestOf({
  node,
  tree,
  loading,
  failed,
  onLoadAll,
}: {
  node: LinesNode
  tree: LinesTree
  loading: ReadonlySet<string>
  failed: ReadonlyMap<string, unknown>
  onLoadAll: (node: Pick<LinesNode, 'id'>) => void
}) {
  const missing = linesMissing(node, tree)
  if (missing <= 0) return null
  const shown = tree.children.get(node.id)?.length ?? 0
  if (failed.has(node.id))
    return (
      <StateView
        state="failed"
        message={`These people could not be loaded. ${humanError(failed.get(node.id))}`}
        action={
          <Button variant="secondary" size="small" onClick={() => onLoadAll(node)}>
            Try again
          </Button>
        }
      />
    )
  if (loading.has(node.id))
    return <StateView state="loading" message={`Loading who is under ${linesName(node)}`} />
  return <ListRow muted title={moreLabel(node, shown, missing)} onClick={() => onLoadAll(node)} />
}

export function ReportingFocus(props: ReportingFocusProps) {
  const { tree, focusId, you, show, loading, failed, onLoadAll } = props
  const focus = focusId ? tree.nodes.get(focusId) : undefined
  const latest = useRef(props)
  latest.current = props
  const missing = focus ? linesMissing(focus, tree) : 0
  const idle = focus ? !loading.has(focus.id) && !failed.has(focus.id) : false
  useEffect(() => {
    const now = latest.current
    const node = now.focusId ? now.tree.nodes.get(now.focusId) : undefined
    if (node && missing > 0 && idle) now.onLoadAll(node)
  }, [focusId, missing, idle])
  const cards = (ids: readonly string[]) =>
    ids.flatMap((id) => {
      const node = tree.nodes.get(id)
      return node ? [lineCard(node, you, show, props.levels)] : []
    })
  if (!focus) {
    const more = Math.min(props.rootsMissing, 50)
    return (
      <OrgChartFocus
        label="Reporting lines"
        aboveLabel="Managers"
        above={[]}
        groups={[
          {
            id: 'top',
            label: 'Top of the company',
            cards: cards(tree.roots),
            filterable: props.rootsMissing <= 0 && !props.rootsLoading,
            footer: props.rootsLoading ? (
              <StateView state="loading" message="Loading more people at the top" />
            ) : props.rootsError !== undefined ? (
              <StateView
                state="failed"
                message={`These people could not be loaded. ${humanError(props.rootsError)}`}
                action={
                  <Button variant="secondary" size="small" onClick={props.onMoreRoots}>
                    Try again
                  </Button>
                }
              />
            ) : more > 0 ? (
              <ListRow
                muted
                title={`Show ${formatNumber(more)} more at the top`}
                onClick={props.onMoreRoots}
              />
            ) : undefined,
          },
        ]}
      />
    )
  }
  const chain = linesChain(tree, focus.id).slice(0, -1)
  const kids = tree.children.get(focus.id) ?? []
  const reports = kids.filter((id) => tree.nodes.get(id)?.kind !== 'agent')
  const agents = kids.filter((id) => tree.nodes.get(id)?.kind === 'agent')
  const parent = focus.parent_id ? tree.nodes.get(focus.parent_id) : undefined
  const siblings = parent
    ? (tree.children.get(parent.id) ?? []).filter(
        (id) => id !== focus.id && tree.nodes.get(id)?.kind !== 'agent',
      )
    : []
  const rest = (
    <RestOf node={focus} tree={tree} loading={loading} failed={failed} onLoadAll={onLoadAll} />
  )
  return (
    <OrgChartFocus
      label="Reporting lines"
      aboveLabel="Managers"
      above={cards(chain)}
      focus={lineCard(focus, you, show, props.levels)}
      focusAction={
        <Button asChild variant="inline">
          <AppLink href={nodeHref(focus)}>Open profile</AppLink>
        </Button>
      }
      note={
        focus.root_reason === 'manager_not_listed' ? (
          <p className="org-focus__empty">Their manager is not in the directory.</p>
        ) : focus.root_reason === 'manager_cycle' ? (
          <p className="org-focus__empty">Their reporting line loops back to them.</p>
        ) : undefined
      }
      groups={[
        {
          id: 'reports',
          label: focus.kind === 'agent' ? 'Agents under it' : 'Direct reports',
          cards: cards(reports.length > 0 || agents.length === 0 ? reports : []),
          empty:
            focus.children_count === 0 && missing === 0 ? 'Nobody reports to them.' : undefined,
          footer: agents.length === 0 ? rest : undefined,
        },
        ...(agents.length > 0
          ? [
              {
                id: 'agents',
                label: 'Agents',
                cards: cards(agents),
                footer: rest,
              },
            ]
          : []),
        ...(parent && siblings.length > 0
          ? [
              {
                id: 'peers',
                label: `Also reports to ${linesName(parent)}`,
                cards: cards(siblings.slice(0, PEER_LIMIT)),
                footer:
                  siblings.length > PEER_LIMIT ? (
                    <ListRow
                      muted
                      href={focusHref(parent, show, props.levels)}
                      title={`Show everyone under ${linesName(parent)}`}
                    />
                  ) : undefined,
              },
            ]
          : []),
      ]}
    />
  )
}

function teamCard(card: DirectoryPersonCard): OrgChartFocusCard {
  return {
    id: card.email,
    title: personName(card),
    href: personHref(card.email),
    subtitle: card.title ?? undefined,
    avatar: <PersonFace person={card} size={32} />,
    searchText: [personName(card), card.email, card.title ?? ''],
  }
}

export function TeamFocus({ person }: { person: DirectoryPerson }) {
  return (
    <OrgChartFocus
      label="Team"
      aboveLabel="Reports to"
      above={person.manager ? [teamCard(person.manager)] : []}
      focus={{
        id: person.email,
        title: personName(person),
        href: personHref(person.email),
        subtitle: person.title ?? undefined,
        avatar: <PersonFace person={person} size={32} />,
      }}
      focusAction={
        <Button asChild variant="inline">
          <AppLink href={peopleHref({ focus: person.email }, 'chart')}>Open in chart</AppLink>
        </Button>
      }
      groups={[
        {
          id: 'team-reports',
          label: 'Direct reports',
          cards: person.reports.map(teamCard),
          empty: 'Nobody reports to them.',
        },
      ]}
    />
  )
}

import { Button } from '@keboola/design'
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { Segmented, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import {
  OrgChartReserve,
  OrgChartTeam,
  type OrgChartTeamAgent,
  type OrgChartTeamPerson,
} from '../../patterns/OrgChart'
import { linesKey, reportingLines, type LinesQuery } from './api'
import { agentHref, linesName, type LinesNode } from './model'
import { chartFromHref } from './peopleView'
import { Mark, chartCounts, chartNote, chartSub } from './orgChartNodes'
import { emptyAdminAction } from './PeopleIndex'
import { teamLinesOf } from './teamLines'

export type ChartShape = 'team' | 'tree'

export function ChartShapeSwitch({
  shape,
  onShape,
}: {
  shape: ChartShape
  onShape: (shape: ChartShape) => void
}) {
  return (
    <Segmented
      type="single"
      size="small"
      aria-label="Chart shape"
      value={shape}
      onValueChange={(value) => {
        if (value === 'team' || value === 'tree') onShape(value)
      }}
    >
      <Segmented.Item value="team">Team</Segmented.Item>
      <Segmented.Item value="tree">Whole tree</Segmented.Item>
    </Segmented>
  )
}

const emailOf = (id: string): string => id.replace(/^person:/, '')

const teamQuery = (focus: string | undefined, includeAgents: boolean): LinesQuery =>
  focus ? { depth: 0, focus, includeAgents } : { depth: 1, includeAgents }

function agentOf(node: LinesNode): OrgChartTeamAgent {
  const id = node.id.slice('agent:'.length)
  return { id, name: linesName(node), avatarSeed: id, href: agentHref(id) }
}

function personOf(
  node: LinesNode,
  viewer: string | undefined,
  size: number,
  agents?: readonly LinesNode[],
): OrgChartTeamPerson {
  const missing = agents ? Math.max(0, (node.agent_count ?? 0) - agents.length) : 0
  return {
    id: node.id,
    name: linesName(node),
    subtitle: chartSub(node),
    avatar: <Mark node={node} size={size} />,
    counts: chartCounts(node) ?? undefined,
    note: chartNote(node),
    you: Boolean(viewer && node.email && node.email.toLowerCase() === viewer.toLowerCase()),
    agents: agents?.map(agentOf),
    agentsMore:
      missing > 0 && node.email ? { count: missing, href: chartFromHref(node.email) } : undefined,
  }
}

function notFound(error: unknown): boolean {
  return error instanceof ApiError && error.status === 404
}

export function TeamChart({
  focus,
  includeAgents,
  viewer,
  selected,
  shape,
  onShape,
  onFocus,
  onOpenPerson,
  onOpenAgent,
  isAdmin,
}: {
  isAdmin: boolean
  focus: string | undefined
  includeAgents: boolean
  viewer: string | undefined
  selected?: string
  shape: ChartShape
  onShape: (shape: ChartShape) => void
  onFocus: (email: string | undefined) => void
  onOpenPerson: (email: string) => void
  onOpenAgent: (id: string) => void
}) {
  const client = useQueryClient()
  const query = teamQuery(focus, includeAgents)
  const answer = useQuery({
    queryKey: linesKey(query),
    queryFn: () => reportingLines(query),
    placeholderData: keepPreviousData,
  })
  const prefetch = (id: string) => {
    if (!id.startsWith('person:')) return
    const next = teamQuery(emailOf(id), includeAgents)
    void client.prefetchQuery({
      queryKey: linesKey(next),
      queryFn: () => reportingLines(next),
      staleTime: 30_000,
    })
  }
  const framed = (content: ReactNode) => <OrgChartReserve>{content}</OrgChartReserve>
  if (answer.isPending) return framed(<StateView state="loading" message="Loading the org chart" />)
  if (answer.isError && !answer.data) {
    if (notFound(answer.error) && focus)
      return framed(
        <StateView
          state="nothing_found"
          message={`${focus} is not in the reporting lines. Find them in People, or start from the top.`}
          action={<Button onClick={() => onFocus(undefined)}>Back to the top</Button>}
        />,
      )
    return framed(
      <StateView
        state="failed"
        message={`The org chart could not be loaded. ${humanError(answer.error)}`}
        action={<Button onClick={() => void answer.refetch()}>Try again</Button>}
      />,
    )
  }
  const data = answer.data
  const team = teamLinesOf(data)
  if (!data || data.directory_empty || !team)
    return framed(
      <StateView
        state="empty"
        size="page"
        title="Nobody is in the directory yet"
        message={
          isAdmin
            ? 'Import an HR export or connect the identity provider in Admin → Directory; reporting lines follow each person’s manager.'
            : 'An admin imports an HR export or connects the identity provider; reporting lines follow each person’s manager.'
        }
        action={isAdmin ? emptyAdminAction() : undefined}
      />,
    )
  const viewerIn = Boolean(viewer && !data.viewer_outside_directory)
  const youAreFocus = Boolean(viewer && team.focus.email?.toLowerCase() === viewer.toLowerCase())
  const focusName = linesName(team.focus)
  const reportsWord = pluralize(team.reports.length, 'direct report', 'direct reports')
  return framed(
    <OrgChartTeam
      label="Org chart"
      busy={answer.isFetching && answer.isPlaceholderData}
      trail={team.trail.map((node) => ({ id: node.id, label: linesName(node) }))}
      manager={team.manager ? personOf(team.manager, viewer, 28) : undefined}
      focus={personOf(team.focus, viewer, 44, team.agents)}
      reports={team.reports.map((node) => personOf(node, viewer, 36))}
      reportsLabel={`${focusName} · ${reportsWord}`}
      emptyLabel={`Nobody reports to ${focusName}.`}
      selected={selected}
      openLabel="Details"
      others={
        team.others.length > 0
          ? {
              label: `Also at the top · ${pluralize(team.others.length + team.othersMore, 'person', 'people')}`,
              note:
                team.othersMore > 0
                  ? `The first ${team.others.length} are shown; Whole tree pages through the rest.`
                  : 'They have no manager in the directory.',
              people: team.others.map((node) => personOf(node, viewer, 36)),
            }
          : undefined
      }
      strays={
        includeAgents && team.strays.length > 0
          ? {
              title: 'Agents with no owner',
              note: 'Their accountable person is not in the directory, so they have no place in the chart.',
              agents: team.strays.map(agentOf),
            }
          : undefined
      }
      controls={
        <>
          <ChartShapeSwitch shape={shape} onShape={onShape} />
          {viewerIn && !youAreFocus && viewer && (
            <Button variant="invisible" size="small" onClick={() => onFocus(viewer)}>
              Show my team
            </Button>
          )}
          {focus && (
            <Button variant="invisible" size="small" onClick={() => onFocus(undefined)}>
              Back to the top
            </Button>
          )}
        </>
      }
      onFocus={(id) => {
        if (id.startsWith('person:')) onFocus(emailOf(id))
        else onOpenAgent(id.slice('agent:'.length))
      }}
      onOpen={(id) => {
        if (id.startsWith('person:')) onOpenPerson(emailOf(id))
        else onOpenAgent(id.slice('agent:'.length))
      }}
      onOpenAgent={onOpenAgent}
      onPrefetch={prefetch}
    />,
  )
}

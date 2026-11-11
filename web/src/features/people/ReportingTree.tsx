import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { AppLink, ListRow, StateView } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { SectionCard } from '../../patterns/SectionCard'
import { peopleApi, peopleKey, searchAll, unitsKey } from './api'
import {
  agentLedUnits,
  buildOrgTree,
  expandedEverywhere,
  findOrgNode,
  orgName,
  personHref,
  toggleExpanded,
  type ExpandState,
  type OrgNode,
} from './model'
import { OrgChart } from './OrgTree'

export type ReportingLinesShow = 'people' | 'agents'

function useReportingLines(show: ReportingLinesShow) {
  const search = { includeAgents: show === 'agents' }
  return useQuery({ queryKey: [...peopleKey(search), 'all'], queryFn: () => searchAll(search) })
}

function personKeyOf(email: string): string {
  return `p:${email.trim().toLowerCase()}`
}

export function ReportingTree({
  show,
  from,
  onFrom,
}: {
  show: ReportingLinesShow
  from: string | undefined
  onFrom: (email: string | undefined) => void
}) {
  const rows = useReportingLines(show)
  const units = useQuery({ queryKey: unitsKey, queryFn: peopleApi.units })
  const agentLed = useMemo(
    () => (show === 'agents' ? agentLedUnits(units.data?.units ?? []) : []),
    [units.data, show],
  )
  const all = useMemo(
    () => (rows.data ? buildOrgTree(rows.data.items, agentLed) : []),
    [rows.data, agentLed],
  )
  const start = from ? findOrgNode(all, personKeyOf(from)) : undefined
  const roots = start ? [start] : all
  const [state, setState] = useState<ExpandState>({})
  const top = all.length === 1 && all[0] ? orgName(all[0]) : 'the top'
  const missing = from !== undefined && start === undefined
  const title = start ? `From: ${orgName(start)}` : missing ? `From: ${from}` : `From: ${top}`
  const anchor = start ?? (all.length === 1 ? all[0] : undefined)
  const correctionHref =
    anchor && anchor.kind === 'person' ? personHref(anchor.row.email ?? anchor.row.key) : undefined

  if (rows.isPending) return <StateView state="loading" message="Loading reporting lines" />
  if (rows.isError)
    return (
      <StateView
        state="failed"
        message={`The reporting lines could not be loaded. ${humanError(rows.error)}`}
        action={<Button onClick={() => void rows.refetch()}>Try again</Button>}
      />
    )
  if (all.length === 0)
    return (
      <StateView
        state="empty"
        size="page"
        title="Nobody is in the directory yet"
        message="An admin imports an HR export; reporting lines follow each person's manager."
      />
    )

  return (
    <SectionCard
      id="reporting-lines"
      title={title}
      titleAs="h2"
      description={
        <>
          A card is a person; <b>Agent</b> marks an agent under the person who answers for it and{' '}
          <b>Agent-led</b> a unit an agent leads. Open a lead’s card and choose Show their reporting
          line to start from them. A line is wrong?{' '}
          {correctionHref ? (
            <AppLink href={correctionHref}>Report a correction</AppLink>
          ) : (
            'Open the person’s card and choose Report a correction'
          )}
          .
        </>
      }
      actions={
        <>
          {from && (
            <Button variant="secondary" size="small" onClick={() => onFrom(undefined)}>
              From the top
            </Button>
          )}
          <Button
            variant="secondary"
            size="small"
            onClick={() => setState(expandedEverywhere(roots, true))}
          >
            Expand all
          </Button>
          <Button
            variant="secondary"
            size="small"
            onClick={() => setState(expandedEverywhere(roots, false))}
          >
            Collapse all
          </Button>
        </>
      }
    >
      {missing ? (
        <StateView
          state="nothing_found"
          message={`${from} is not among the ${formatNumber(rows.data?.items.length ?? 0)} people read for this tree. Open their card from People, or start from the top.`}
          action={<Button onClick={() => onFrom(undefined)}>From the top</Button>}
        />
      ) : (
        <OrgChart
          roots={roots}
          state={state}
          onToggle={(node: OrgNode) => setState((prev) => toggleExpanded(prev, node))}
        />
      )}
      {(rows.data?.more ?? 0) > 0 && (
        <ListRow
          interactive={false}
          muted
          title={`Showing ${formatNumber(rows.data?.items.length ?? 0)} of ${formatNumber(rows.data?.total ?? 0)}. Search People for the rest.`}
        />
      )}
    </SectionCard>
  )
}

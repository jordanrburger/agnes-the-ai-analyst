import { AgentAvatar } from '../../patterns/AgentAvatar'
import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { humanError } from '../../api/errorMessages'
import type { ApiClient } from '../../api/client'
import {
  AppLink,
  DetailPage,
  formatNumber,
  GroupHeading,
  ListRow,
  StateView,
  StatusMark,
  type DetailSection,
} from '../../patterns'
import {
  directoryUnit,
  peopleKey,
  searchAll,
  unitKey,
  type DirectoryUnit,
  type PeopleSearchAll,
} from './api'
import {
  agentHref,
  isAgentLed,
  needsWord,
  personHref,
  personName,
  rowName,
  unitHref,
  type PeopleSearchRow,
  type UnitNode,
} from './model'
import { AgentBadge } from './PeopleTable'
import { chartFocusHref } from './peopleView'
import { PeopleSearchRows, QuickFilterRows } from './QuickFilter'
import { AgentLedBadge, UnitTitle, unitCounts } from './UnitTreePane'

interface UnitDetailProps {
  api: ApiClient
  param: string
  node: UnitNode | undefined
  backHref: string | undefined
}

function chartLink(email: string | undefined, agentId?: string): ReactNode {
  const href = agentId
    ? chartFocusHref(`agent:${agentId}`, { agents: true })
    : email
      ? chartFocusHref(email)
      : undefined
  if (!href) return undefined
  return (
    <Button asChild variant="secondary">
      <AppLink href={href}>Open in chart</AppLink>
    </Button>
  )
}

const AGENTS = { one: 'agent', other: 'agents' }
const PEOPLE = { one: 'person', other: 'people' }
const UNITS = { one: 'sub-unit', other: 'sub-units' }

const isAgent = (row: PeopleSearchRow) => row.kind === 'agent'

function agentText(row: PeopleSearchRow): string[] {
  return [
    rowName(row),
    row.agent?.role ?? '',
    row.under?.name ?? '',
    row.accountable ? personName(row.accountable) : '',
  ]
}

function groupByAccountable(rows: readonly PeopleSearchRow[]) {
  const groups = new Map<string, { label: string; rows: PeopleSearchRow[] }>()
  for (const row of rows) {
    const key = row.accountable?.email ?? ''
    const label = row.accountable ? personName(row.accountable) : 'No accountable person'
    const group = groups.get(key) ?? { label, rows: [] }
    group.rows.push(row)
    groups.set(key, group)
  }
  return [...groups.values()].sort((a, b) => a.label.localeCompare(b.label))
}

function AgentList({ rows }: { rows: readonly PeopleSearchRow[] }) {
  return (
    <>
      {groupByAccountable(rows).map((group) => (
        <div key={group.label} role="group" aria-label={`Agents ${group.label} answers for`}>
          <GroupHeading label={group.label} count={group.rows.length} level="h3" />
          {group.rows.map((row) => {
            const word = needsWord(row.agent?.needs ?? null, row.accountable)
            return (
              <ListRow
                key={row.key}
                size="large"
                href={agentHref(row.key)}
                mark={
                  <AgentAvatar seed={row.key} size={32} outline={row.agent?.status === 'draft'} />
                }
                title={
                  <>
                    {rowName(row)} <AgentBadge />
                  </>
                }
                sub={
                  [row.agent?.role, row.under ? `under ${row.under.name}` : null]
                    .filter(Boolean)
                    .join(' · ') || undefined
                }
                trailing={
                  word ? (
                    <StatusMark quiet tone="needs-you" label={word} />
                  ) : row.agent?.status === 'draft' ? (
                    <StatusMark quiet tone="draft" />
                  ) : undefined
                }
              />
            )
          })}
        </div>
      ))}
    </>
  )
}

function UnitAgents({
  param,
  data,
  partialNote,
}: {
  param: string
  data: PeopleSearchAll
  partialNote: ReactNode
}) {
  const ordered = groupByAccountable(data.items.filter(isAgent)).flatMap((group) => group.rows)
  return (
    <PeopleSearchRows
      loaded={{ ...data, items: ordered }}
      query={unitSearch(param)}
      pick={isAgent}
      urlParam="agents"
      noun={AGENTS}
      searchText={agentText}
      nothingFound="No agent in this unit matches your search."
      partialNote={partialNote}
    >
      {(rows) => <AgentList rows={rows} />}
    </PeopleSearchRows>
  )
}

function Loaded<T>({
  query,
  loading,
  failed,
  children,
}: {
  query: { isPending: boolean; isError: boolean; error: unknown; refetch: () => unknown; data?: T }
  loading: string
  failed: string
  children: (data: T) => ReactNode
}) {
  if (query.isPending) return <StateView state="loading" message={loading} />
  if (query.isError || query.data === undefined)
    return (
      <StateView
        state="failed"
        message={`${failed} ${humanError(query.error)}`}
        action={
          <Button variant="secondary" onClick={() => void query.refetch()}>
            Try again
          </Button>
        }
      />
    )
  return <>{children(query.data)}</>
}

function unitSearch(param: string) {
  return { unit: param, includeAgents: true }
}

function useUnitRows(param: string) {
  const search = unitSearch(param)
  return useQuery({
    queryKey: [...peopleKey(search), 'all'],
    queryFn: () => searchAll(search),
  })
}

function SubUnits({ units }: { units: readonly UnitNode[] }) {
  return (
    <QuickFilterRows
      rows={units}
      noun={UNITS}
      searchText={(child) => [
        child.name,
        child.lead?.name ?? '',
        child.accountable ? personName(child.accountable) : '',
      ]}
      nothingFound="No sub-unit matches your search."
    >
      {(visible) =>
        visible.map((child) => (
          <ListRow
            key={child.unit_path.join('/')}
            href={unitHref(child.unit_path)}
            title={<UnitTitle unit={child} />}
            sub={unitCounts(child)}
          />
        ))
      }
    </QuickFilterRows>
  )
}

function AgentLedDetail({
  param,
  node,
  backHref,
}: {
  param: string
  node: UnitNode
  backHref: string | undefined
}) {
  const rows = useUnitRows(param)
  const agents = (rows.data?.items ?? []).filter(isAgent)
  const more = rows.data?.more ?? 0
  const lead = node.lead
  const accountable = node.accountable
  const sections: DetailSection[] = [
    {
      id: 'agents',
      title: 'Agents',
      frame: false,
      body:
        rows.data && (agents.length > 0 || more > 0) ? (
          <UnitAgents
            param={param}
            data={rows.data}
            partialNote={
              <ListRow
                interactive={false}
                title={`Showing ${formatNumber(agents.length)} of ${formatNumber(agents.length + more)}. Search to find the rest.`}
              />
            }
          />
        ) : (
          <StateView
            state="empty"
            message={
              lead
                ? `No agent sits under ${lead.name} yet. An agent joins this unit when its owner puts it under ${lead.name}.`
                : 'No agent sits in this unit yet.'
            }
          />
        ),
    },
    ...(node.children.length > 0
      ? [
          {
            id: 'sub-units',
            title: 'Sub-units',
            frame: false,
            body: <SubUnits units={node.children} />,
          } satisfies DetailSection,
        ]
      : []),
  ]
  return (
    <DetailPage<PeopleSearchAll>
      query={{ ...rows, refetch: () => void rows.refetch() }}
      header={() => ({
        title: node.name,
        badges: <AgentLedBadge />,
        subtitle: 'A unit of agents under one agent; no person is a member.',
        back: backHref ? { href: backHref, label: 'Units' } : undefined,
        secondaryAction: lead ? chartLink(undefined, lead.id) : undefined,
        facts: [
          {
            label: 'Led by',
            value: lead ? (
              <AppLink href={agentHref(lead.id)}>{lead.name}</AppLink>
            ) : (
              'An agent you cannot see'
            ),
          },
          {
            label: 'Accountable person',
            value: accountable ? (
              <AppLink href={personHref(accountable.email)}>{personName(accountable)}</AppLink>
            ) : (
              'Nobody'
            ),
          },
          { label: 'Agents', value: formatNumber(node.agent_count) },
        ],
      })}
      sections={() => sections}
      loading="Loading this unit…"
      notFound={<StateView state="not_found" message="This agent-led unit no longer exists." />}
    />
  )
}

export function UnitDetail(props: UnitDetailProps) {
  if (props.node && isAgentLed(props.node))
    return <AgentLedDetail param={props.param} node={props.node} backHref={props.backHref} />
  return <PeopleUnitDetail {...props} />
}

function PeopleUnitDetail({ api, param, node, backHref }: UnitDetailProps) {
  const unit = useQuery({ queryKey: unitKey(param), queryFn: () => directoryUnit(api, param) })
  const rows = useUnitRows(param)
  const more = rows.data?.more ?? 0
  const shown = rows.data?.items.length ?? 0
  const partialRow = (rest: string) =>
    more > 0 ? (
      <ListRow
        interactive={false}
        title={`Showing ${formatNumber(shown)} of ${formatNumber(shown + more)}. ${rest}`}
      />
    ) : null
  const moreRow = partialRow('Search People for the rest.')
  const agents = (rows.data?.items ?? []).filter(isAgent)
  const children = node?.children ?? []

  const listSections = (found: DirectoryUnit): DetailSection[] => [
    {
      id: 'people',
      title: 'People',
      frame: false,
      body:
        (found.direct_members ?? []).length > 0 ? (
          <QuickFilterRows
            rows={found.direct_members ?? []}
            noun={PEOPLE}
            searchText={(member) => [member.name ?? '', member.email, member.title ?? '']}
            nothingFound="Nobody in this unit matches your search."
          >
            {(visible) =>
              visible.map((member) => (
                <ListRow
                  key={member.email}
                  href={personHref(member.email)}
                  title={personName({ name: member.name ?? null, email: member.email })}
                  sub={member.title ?? undefined}
                />
              ))
            }
          </QuickFilterRows>
        ) : (
          <StateView state="empty" message="Nobody sits directly in this unit." />
        ),
    },
    {
      id: 'agents',
      title: 'Agents',
      frame: false,
      body: (
        <Loaded query={rows} loading="Loading agents" failed="The agents could not be loaded.">
          {(data) =>
            agents.length > 0 || more > 0 ? (
              <UnitAgents
                param={param}
                data={data}
                partialNote={partialRow('Search to find the rest.')}
              />
            ) : (
              <StateView state="empty" message="No agents work in this unit." />
            )
          }
        </Loaded>
      ),
    },
    ...(children.length > 0
      ? [
          {
            id: 'sub-units',
            title: 'Sub-units',
            frame: false,
            body: <SubUnits units={children} />,
          } satisfies DetailSection,
        ]
      : []),
  ]

  return (
    <DetailPage<DirectoryUnit>
      query={{ ...unit, refetch: () => void unit.refetch() }}
      header={(found) => ({
        title: found.unit,
        subtitle: unitCounts({
          member_count: node?.member_count ?? found.member_count,
          agent_count: node?.agent_count ?? 0,
        }),
        back: backHref ? { href: backHref, label: 'Units' } : undefined,
        secondaryAction: chartLink(
          found.direct_members?.[0]?.email ??
            rows.data?.items.find((row) => row.kind === 'person')?.email ??
            undefined,
        ),
      })}
      sections={listSections}
      loading="Loading this unit…"
      notFound={
        <StateView state="not_found" message="No unit with this name is in the directory." />
      }
    />
  )
}

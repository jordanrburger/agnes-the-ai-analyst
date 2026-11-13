import { AgentAvatar } from '../../patterns/AgentAvatar'
import { Button } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useMemo, type ReactNode } from 'react'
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
import { Segmented } from '../../patterns/Segmented'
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
  agentLedUnits,
  isAgentLed,
  needsWord,
  personHref,
  personName,
  rowName,
  unitHref,
  type PeopleSearchRow,
  type UnitNode,
} from './model'
import { OrgTree } from './OrgTree'
import { AgentBadge } from './PeopleTable'
import { AgentLedBadge, UnitTitle, unitCounts } from './UnitTreePane'

export type UnitDisplay = 'list' | 'tree'

interface UnitDetailProps {
  api: ApiClient
  param: string
  node: UnitNode | undefined
  display: UnitDisplay
  onDisplay: (display: UnitDisplay) => void
  backHref: string | undefined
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

function useUnitRows(param: string) {
  const search = { unit: param, includeAgents: true }
  return useQuery({
    queryKey: [...peopleKey(search), 'all'],
    queryFn: () => searchAll(search),
  })
}

function SubUnits({ units }: { units: readonly UnitNode[] }) {
  return (
    <>
      {units.map((child) => (
        <ListRow
          key={child.unit_path.join('/')}
          href={unitHref(child.unit_path)}
          title={<UnitTitle unit={child} />}
          sub={unitCounts(child)}
        />
      ))}
    </>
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
  const agents = (rows.data?.items ?? []).filter((row) => row.kind === 'agent')
  const more = rows.data?.more ?? 0
  const lead = node.lead
  const accountable = node.accountable
  const sections: DetailSection[] = [
    {
      id: 'agents',
      title: 'Agents',
      frame: false,
      body:
        agents.length > 0 ? (
          <>
            <AgentList rows={agents} />
            {more > 0 && (
              <ListRow
                interactive={false}
                title={`Showing ${formatNumber(agents.length)} of ${formatNumber(agents.length + more)}. Search People for the rest.`}
              />
            )}
          </>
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

function PeopleUnitDetail({ api, param, node, display, onDisplay, backHref }: UnitDetailProps) {
  const unit = useQuery({ queryKey: unitKey(param), queryFn: () => directoryUnit(api, param) })
  const rows = useUnitRows(param)
  const more = rows.data?.more ?? 0
  const shown = rows.data?.items.length ?? 0
  const moreRow =
    more > 0 ? (
      <ListRow
        interactive={false}
        title={`Showing ${formatNumber(shown)} of ${formatNumber(shown + more)}. Search People for the rest.`}
      />
    ) : null
  const agents = (rows.data?.items ?? []).filter((row) => row.kind === 'agent')
  const children = node?.children ?? []
  const agentLed = useMemo(() => agentLedUnits(node?.children ?? []), [node])

  const listSections = (found: DirectoryUnit): DetailSection[] => [
    {
      id: 'people',
      title: 'People',
      frame: false,
      body:
        found.direct_members.length > 0 ? (
          <>
            {found.direct_members.map((member) => (
              <ListRow
                key={member.email}
                href={personHref(member.email)}
                title={personName({ name: member.name ?? null, email: member.email })}
                sub={member.title ?? undefined}
              />
            ))}
          </>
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
          {() =>
            agents.length > 0 ? (
              <>
                <AgentList rows={agents} />
                {moreRow}
              </>
            ) : more > 0 ? (
              moreRow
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

  const treeSections: DetailSection[] = [
    {
      id: 'reporting-lines',
      title: 'Reporting lines',
      frame: false,
      body: (
        <Loaded
          query={rows}
          loading="Loading reporting lines"
          failed="The reporting lines could not be loaded."
        >
          {(data) =>
            data.items.length > 0 ? (
              <>
                <OrgTree rows={data.items} agentLed={agentLed} />
                {moreRow}
              </>
            ) : (
              <StateView state="empty" message="Nobody is in this unit yet." />
            )
          }
        </Loaded>
      ),
    },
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
        secondaryAction: (
          <Segmented
            type="single"
            size="small"
            aria-label="Display"
            value={display}
            onValueChange={(value: string) => {
              if (value === 'list' || value === 'tree') onDisplay(value)
            }}
          >
            <Segmented.Item value="list">List</Segmented.Item>
            <Segmented.Item value="tree">Tree</Segmented.Item>
          </Segmented>
        ),
      })}
      sections={(found) => (display === 'tree' ? treeSections : listSections(found))}
      loading="Loading this unit…"
      notFound={
        <StateView state="not_found" message="No unit with this name is in the directory." />
      }
    />
  )
}

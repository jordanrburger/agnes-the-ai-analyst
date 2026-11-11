import { AgentAvatar } from '../../patterns/AgentAvatar'
import { Badge } from '@keboola/design'
import type { ReactNode } from 'react'
import { LogoOrMonogram } from '../../patterns/LogoOrMonogram'
import { AppLink, ResourceName, StatusMark, TagChip, type Column } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import {
  agentHref,
  needsWord,
  matchedCapability,
  personHref,
  personName,
  rowChips,
  rowName,
  unitLabel,
  type PeopleSearchRow,
  type RowChip,
} from './model'

export function rowHref(row: PeopleSearchRow): string {
  return row.kind === 'agent' ? agentHref(row.key) : personHref(row.email ?? row.key)
}

export function PersonFace({
  person,
  size = 24,
}: {
  person: { name?: string | null; email?: string | null }
  size?: number
}) {
  const label = person.name?.trim() || person.email?.split('@')[0] || '?'
  return <LogoOrMonogram name={label} seed={person.email ?? label} size={size} />
}

export function AgentBadge() {
  return (
    <Badge variant="tag" color="blue-inverse">
      Agent
    </Badge>
  )
}

function AgentMark({ row }: { row: PeopleSearchRow }) {
  const word = needsWord(row.agent?.needs ?? null, row.accountable)
  if (word) return <StatusMark quiet tone="needs-you" label={word} />
  if (row.agent?.status === 'draft') return <StatusMark quiet tone="draft" />
  return null
}

function Chip({ chip }: { chip: RowChip }) {
  if (chip.kind === 'capability')
    return (
      <TagChip active title={chip.confirmed ? `${chip.text}, confirmed` : chip.text}>
        {chip.text}
        {chip.confirmed && <span className="tw:sr-only">, confirmed Capability</span>}
      </TagChip>
    )
  return <TagChip active={chip.matched}>{chip.text}</TagChip>
}

function PersonMeta({ row }: { row: PeopleSearchRow }) {
  const chips = rowChips(row)
  const count = row.agent_count > 0
  if (!row.title && chips.length === 0 && !count) return null
  return (
    <>
      {row.title}
      {row.title && (chips.length > 0 || count) ? ' · ' : null}
      {chips.map((chip) => (
        <Chip key={chip.key} chip={chip} />
      ))}
      {count && <TagChip>{pluralize(row.agent_count, 'agent')}</TagChip>}
    </>
  )
}

function agentMeta(row: PeopleSearchRow): ReactNode {
  const facts = [row.agent?.role, row.agent?.trust].filter(Boolean).join(' · ')
  const [lead] = matchedCapability(row) ? rowChips(row, 1) : []
  const chip = lead ? (
    <>
      <Chip chip={lead} />
      {facts || row.accountable ? ' · ' : null}
    </>
  ) : null
  if (!row.accountable)
    return chip ? (
      <>
        {chip}
        {facts}
      </>
    ) : (
      facts || undefined
    )
  const name = personName(row.accountable)
  return (
    <>
      {chip}
      {facts ? `${facts} · ` : null}
      <span>
        answers for it: <AppLink href={personHref(row.accountable.email)}>{name}</AppLink>
      </span>
    </>
  )
}

function NameCell({ row }: { row: PeopleSearchRow }) {
  const href = rowHref(row)
  if (row.kind === 'agent') {
    return (
      <ResourceName
        mark={<AgentAvatar seed={row.key} size={24} outline={row.agent?.status === 'draft'} />}
        title={rowName(row)}
        href={href}
        badge={<AgentBadge />}
        meta={agentMeta(row)}
        flags={<AgentMark row={row} />}
      />
    )
  }
  return (
    <ResourceName
      mark={<PersonFace person={{ name: row.name, email: row.email ?? row.key }} />}
      title={rowName(row)}
      href={href}
      meta={<PersonMeta row={row} />}
    />
  )
}

function ReportsTo({ row }: { row: PeopleSearchRow }) {
  if (row.kind === 'agent') return null
  return row.manager ? <>{personName(row.manager)}</> : null
}

export function peopleColumns(): Column<PeopleSearchRow>[] {
  return [
    {
      id: 'person',
      header: 'Person',
      cell: (row) => <NameCell row={row} />,
    },
    {
      id: 'unit',
      header: 'Unit',
      cell: (row) => unitLabel(row.unit_path) || row.unit || '',
      col: { width: '240px' },
      compact: 'hide',
    },
    {
      id: 'reports_to',
      header: 'Reports to',
      cell: (row) => <ReportsTo row={row} />,
      col: { width: '200px' },
      compact: 'hide',
    },
  ]
}

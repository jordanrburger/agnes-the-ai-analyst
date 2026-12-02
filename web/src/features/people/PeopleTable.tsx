import { AgentAvatar } from '../../patterns/AgentAvatar'
import { Badge, Button, HoverCard } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { LogoOrMonogram } from '../../patterns/LogoOrMonogram'
import {
  AppLink,
  FactList,
  ResourceName,
  SkeletonBlock,
  StateView,
  StatusMark,
  TagChip,
  type Column,
  type Fact,
} from '../../patterns'
import { humanError } from '../../api/errorMessages'
import { formatNumber } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { peopleApi, personKey } from './api'
import { GroupChips } from './GroupChips'
import { NOT_IN_DIRECTORY } from './peopleView'
import {
  needsWord,
  personHref,
  matchedCapability,
  personName,
  personStatusLabel,
  rowChips,
  rowName,
  unitLabel,
  type PeopleSearchRow,
  type RowChip,
  ANSWERS_HEADER,
  answersLabel,
} from './model'

export interface PeopleLinks {
  row: (row: PeopleSearchRow) => string
  person: (email: string) => string
}

export function PersonFace({
  person,
  size = 24,
  neutral,
}: {
  person: { name?: string | null; email?: string | null }
  size?: number
  neutral?: boolean
}) {
  const label = person.name?.trim() || person.email?.split('@')[0] || '?'
  return <LogoOrMonogram name={label} seed={person.email ?? label} size={size} neutral={neutral} />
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

function AnswersFor({ row }: { row: PeopleSearchRow }) {
  const chips = rowChips(row, 3)
  if (chips.length === 0) return null
  return (
    <>
      {chips.map((chip) => (
        <Chip key={chip.key} chip={chip} />
      ))}
    </>
  )
}

export function PersonCardPreview({ row }: { row: PeopleSearchRow }) {
  const email = row.kind === 'person' && row.email ? row.email : null
  const card = useQuery({
    queryKey: personKey(email ?? ''),
    queryFn: () => peopleApi.person(email ?? ''),
    enabled: email !== null,
  })
  const facts: Fact[] = []
  if (row.title) facts.push({ label: 'Title', value: row.title })
  const unit = unitLabel(row.unit_path) || row.unit
  if (unit) facts.push({ label: 'Unit', value: unit })
  else if (!row.in_directory) facts.push({ label: 'Unit', value: NOT_IN_DIRECTORY })
  if (row.manager) facts.push({ label: 'Reports to', value: personName(row.manager) })
  const chips = rowChips(row, 3)
  if (chips.length > 0)
    facts.push({ label: answersLabel(chips), value: chips.map((chip) => chip.text).join(', ') })
  if (row.agent_count > 0)
    facts.push({ label: 'Agents', value: pluralize(row.agent_count, 'agent') })
  const groups = card.data?.groups ?? []
  if (email && groups.length > 0)
    facts.push({
      label: 'Groups',
      value: <GroupChips groups={groups} max={3} moreHref={personHref(email)} />,
    })
  return (
    <>
      <FactList facts={facts} label={`About ${rowName(row)}`} />
      {email && card.isPending && <SkeletonBlock label="Loading groups" lines={1} />}
      {email && card.isError && (
        <StateView
          state="failed"
          message={`Groups could not be loaded. ${humanError(card.error)}`}
          action={<Button onClick={() => void card.refetch()}>Try again</Button>}
        />
      )}
    </>
  )
}

function PersonPreview({ row }: { row: PeopleSearchRow }) {
  return (
    <HoverCard openDelay={300} closeDelay={120}>
      <HoverCard.Trigger asChild>
        <span>
          <PersonFace person={{ name: row.name, email: row.email ?? row.key }} />
        </span>
      </HoverCard.Trigger>
      <HoverCard.Content align="start" sideOffset={8} collisionPadding={16}>
        <PersonCardPreview row={row} />
      </HoverCard.Content>
    </HoverCard>
  )
}

function agentMeta(row: PeopleSearchRow, links: PeopleLinks): ReactNode {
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
        answers for it: <AppLink href={links.person(row.accountable.email)}>{name}</AppLink>
      </span>
    </>
  )
}

function NameCell({ row, links }: { row: PeopleSearchRow; links: PeopleLinks }) {
  const href = links.row(row)
  if (row.kind === 'agent') {
    return (
      <ResourceName
        mark={<AgentAvatar seed={row.key} size={24} outline={row.agent?.status === 'draft'} />}
        title={rowName(row)}
        href={href}
        badge={<AgentBadge />}
        meta={agentMeta(row, links)}
        flags={<AgentMark row={row} />}
      />
    )
  }
  return (
    <ResourceName
      mark={<PersonPreview row={row} />}
      title={rowName(row)}
      href={href}
      meta={[row.title, personStatusLabel(row)].filter(Boolean).join(' · ') || undefined}
    />
  )
}

function ReportsTo({ row }: { row: PeopleSearchRow }) {
  if (row.kind === 'agent') return null
  return row.manager ? <>{personName(row.manager)}</> : null
}

export interface WhyColumn {
  header: string
  cell: (row: PeopleSearchRow) => ReactNode
  width?: string
}

export type PeopleRowFacts = 'all' | 'placement'

export function peopleColumns(
  links: PeopleLinks,
  why: readonly WhyColumn[] = [],
  facts: PeopleRowFacts = 'all',
): Column<PeopleSearchRow>[] {
  const person: Column<PeopleSearchRow> = {
    id: 'person',
    header: 'Person',
    cell: (row) => <NameCell row={row} links={links} />,
  }
  const reason: Column<PeopleSearchRow>[] = why.map((column, index) => ({
    id: index === 0 ? 'why' : `why-${index}`,
    header: column.header,
    cell: column.cell,
    col: { width: column.width ?? '260px' },
  }))
  const unit: Column<PeopleSearchRow> = {
    id: 'unit',
    header: 'Unit',
    cell: (row) => unitLabel(row.unit_path) || row.unit || '',
    col: { width: '200px' },
    compact: 'hide',
  }
  if (facts === 'placement') return [person, ...reason, unit]
  return [
    person,
    ...reason,
    {
      id: 'answers_for',
      header: ANSWERS_HEADER,
      cell: (row) => <AnswersFor row={row} />,
      col: { width: '280px' },
      compact: 'hide',
    },
    unit,
    {
      id: 'reports_to',
      header: 'Reports to',
      cell: (row) => <ReportsTo row={row} />,
      col: { width: '180px' },
      compact: 'hide',
    },
    {
      id: 'agents',
      header: 'Agents',
      cell: (row) =>
        row.kind === 'person' && row.agent_count > 0 ? formatNumber(row.agent_count) : null,
      col: { width: '90px' },
      compact: 'hide',
    },
  ]
}

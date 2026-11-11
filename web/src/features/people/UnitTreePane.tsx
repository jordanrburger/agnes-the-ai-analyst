import { Badge, Button } from '@keboola/design'
import type { MouseEvent } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  BranchItem,
  BranchList,
  ListRow,
  QUICK_FILTER_THRESHOLD,
  StateView,
  matchesAllTerms,
} from '../../patterns'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { pluralize } from '../../patterns/pluralize'
import { flattenUnits, isAgentLed, unitHref, unitParam, type UnitNode } from './model'

export function AgentLedBadge() {
  return (
    <Badge variant="tag" color="blue-inverse">
      Agent-led
    </Badge>
  )
}

export function UnitTitle({ unit }: { unit: Pick<UnitNode, 'name' | 'kind'> }) {
  if (!isAgentLed(unit)) return <>{unit.name}</>
  return (
    <>
      {unit.name} <AgentLedBadge />
    </>
  )
}

export function unitCounts(
  unit: Pick<UnitNode, 'member_count' | 'agent_count'> & Pick<Partial<UnitNode>, 'kind'>,
): string {
  if (isAgentLed(unit)) return pluralize(unit.agent_count, 'agent')
  const parts = [pluralize(unit.member_count, 'person', 'people')]
  if (unit.agent_count > 0) parts.push(pluralize(unit.agent_count, 'agent'))
  return parts.join(' · ')
}

function filterUnits(units: readonly UnitNode[], term: string): UnitNode[] {
  if (term.trim() === '') return [...units]
  return units.flatMap((unit) => {
    if (matchesAllTerms(unit.name, term)) return [unit]
    const children = filterUnits(unit.children, term)
    return children.length > 0 ? [{ ...unit, children }] : []
  })
}

function plainClick(event: MouseEvent<HTMLAnchorElement>): boolean {
  return !(event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0)
}

function UnitRows({
  units,
  selected,
  onOpen,
}: {
  units: readonly UnitNode[]
  selected: string | undefined
  onOpen: (param: string) => void
}) {
  return (
    <>
      {units.map((unit) => {
        const param = unitParam(unit.unit_path)
        return (
          <UnitBranch key={param} unit={unit} param={param} selected={selected} onOpen={onOpen} />
        )
      })}
    </>
  )
}

function UnitBranch({
  unit,
  param,
  selected,
  onOpen,
}: {
  unit: UnitNode
  param: string
  selected: string | undefined
  onOpen: (param: string) => void
}) {
  return (
    <>
      <ListRow
        href={unitHref(unit.unit_path)}
        onClick={(event: MouseEvent<HTMLAnchorElement>) => {
          if (!plainClick(event)) return
          event.preventDefault()
          onOpen(param)
        }}
        selected={param === selected}
        title={<UnitTitle unit={unit} />}
        sub={unitCounts(unit)}
        clamp={1}
      />
      {unit.children.length > 0 && (
        <BranchList label={`Units in ${unit.name}`}>
          {unit.children.map((child) => {
            const childParam = unitParam(child.unit_path)
            return (
              <BranchItem key={childParam} current={childParam === selected}>
                <UnitBranch unit={child} param={childParam} selected={selected} onOpen={onOpen} />
              </BranchItem>
            )
          })}
        </BranchList>
      )}
    </>
  )
}

export interface UnitTreePaneProps {
  units: UnitNode[] | undefined
  pending: boolean
  failed: boolean
  error: unknown
  onRetry: () => void
  selected: string | undefined
  term: string
  onTerm: (term: string) => void
  onOpen: (param: string) => void
  phone: boolean
}

export function UnitTreePane({
  units,
  pending,
  failed,
  error,
  onRetry,
  selected,
  term,
  onTerm,
  onOpen,
  phone,
}: UnitTreePaneProps) {
  const all = units ?? []
  const filtering = flattenUnits(all).length > QUICK_FILTER_THRESHOLD
  const shown = filtering ? filterUnits(all, term) : all
  return (
    <div className="split-view__list">
      <ListPaneHeader
        title="Units"
        phone={phone}
        search={
          filtering
            ? {
                label: 'Search units',
                placeholder: 'Search by unit name…',
                value: term,
                onChange: onTerm,
              }
            : undefined
        }
      />
      <div className="split-view__rows">
        {pending ? (
          <StateView state="loading" message="Loading units" />
        ) : failed ? (
          <StateView
            state="failed"
            message={`The units could not be loaded. ${humanError(error)}`}
            action={<Button onClick={onRetry}>Try again</Button>}
          />
        ) : all.length === 0 ? (
          <StateView
            state="empty"
            title="Nobody is in the directory yet"
            message="An admin imports an HR export."
          />
        ) : shown.length === 0 ? (
          <StateView
            state="nothing_found"
            message={`No unit matches “${term}”.`}
            action={<Button onClick={() => onTerm('')}>Clear search</Button>}
          />
        ) : (
          <UnitRows units={shown} selected={selected} onOpen={onOpen} />
        )}
      </div>
    </div>
  )
}

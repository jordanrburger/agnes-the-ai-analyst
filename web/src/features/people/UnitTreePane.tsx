import { Badge, Button } from '@keboola/design'
import type { MouseEvent } from 'react'
import { humanError } from '../../api/errorMessages'
import { BranchItem, BranchList, ListRow, StateView, matchesAllTerms } from '../../patterns'
import { ListPaneHeader } from '../../patterns/ListPaneHeader'
import { pluralize } from '../../patterns/pluralize'
import { isAgentLed, unitHref, unitParam, type UnitNode } from './model'
import { NOT_IN_DIRECTORY_PARAM, unitsViewHref } from './peopleView'

export { NOT_IN_DIRECTORY_PARAM }

export const NOT_IN_DIRECTORY = 'Not in the directory'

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

function OutsideRow({
  selected,
  onOpen,
}: {
  selected: string | undefined
  onOpen: (param: string) => void
}) {
  return (
    <ListRow
      href={unitsViewHref(NOT_IN_DIRECTORY_PARAM)}
      onClick={(event: MouseEvent<HTMLAnchorElement>) => {
        if (!plainClick(event)) return
        event.preventDefault()
        onOpen(NOT_IN_DIRECTORY_PARAM)
      }}
      selected={selected === NOT_IN_DIRECTORY_PARAM}
      title={NOT_IN_DIRECTORY}
      sub="Accounts the directory does not know yet"
      clamp={1}
    />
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
  const shown = filterUnits(all, term)
  const outsideShown = term.trim() === '' || matchesAllTerms(NOT_IN_DIRECTORY, term)
  return (
    <div className="split-view__list">
      <ListPaneHeader
        title="Units"
        phone={phone}
        search={{
          label: 'Find a unit',
          placeholder: 'Find a unit…',
          value: term,
          onChange: onTerm,
        }}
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
        ) : shown.length === 0 && !outsideShown ? (
          <StateView
            state="nothing_found"
            message={`No unit matches “${term}”.`}
            action={<Button onClick={() => onTerm('')}>Clear search</Button>}
          />
        ) : all.length === 0 ? (
          <>
            {term.trim() === '' && (
              <StateView
                state="empty"
                title="Nobody is in the directory yet"
                message="An admin imports an HR export."
              />
            )}
            <OutsideRow selected={selected} onOpen={onOpen} />
          </>
        ) : (
          <>
            <UnitRows units={shown} selected={selected} onOpen={onOpen} />
            {outsideShown && <OutsideRow selected={selected} onOpen={onOpen} />}
          </>
        )}
      </div>
    </div>
  )
}

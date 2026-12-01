import type { components } from '../../api/schema'
import { AppLink, Timestamp } from '../../patterns'
import type { ChoiceOption } from '../../patterns/FormPage'
import type { DecisionRequest } from './requests'

export type ConflictSides = components['schemas']['MemoryConflictOut']
type ConflictSide = components['schemas']['MemoryConflictSideOut']

const MEMORY_CONFLICT = 'memory_conflict'

export function conflictSides(request: DecisionRequest): ConflictSides | null {
  return request.origin === MEMORY_CONFLICT ? (request.conflict ?? null) : null
}

function names(people: string[]): string {
  if (people.length <= 2) return people.join(' and ')
  return `${people.slice(0, 2).join(', ')} and ${people.length - 2} more`
}

function label(side: ConflictSide): string {
  if (side.choice === 'new' && side.said_by.length > 0) return `New, from ${names(side.said_by)}`
  return side.label
}

function Source({ side }: { side: ConflictSide }) {
  const parts = []
  if (side.choice === 'current' && side.said_by.length > 0) {
    parts.push(<span key="by">Taught by {names(side.said_by)}</span>)
  }
  if (side.said_at) {
    parts.push(
      <span key="at">
        {side.choice === 'new' ? 'Said ' : 'Last changed '}
        <Timestamp value={side.said_at} />
      </span>,
    )
  }
  if (side.url) {
    parts.push(
      <AppLink key="url" href={side.url} external={/^https?:/.test(side.url)}>
        Open in the Brain
      </AppLink>,
    )
  }
  return parts.length > 0 ? <>{parts.flatMap((part, i) => (i ? [' · ', part] : [part]))}</> : null
}

export function conflictOptions(sides: ConflictSides): ChoiceOption[] {
  return [sides.current, sides.new].map((side) => ({
    value: side.choice,
    label: label(side),
    body:
      side.also && side.also.length > 0 ? (
        <>
          <span>{side.statement}</span>
          {side.also.map((statement, index) => (
            <span key={index}>
              {side.choice === 'current' ? 'Also in the Brain' : 'Also said'}: {statement}
            </span>
          ))}
        </>
      ) : (
        side.statement
      ),
    meta: <Source side={side} />,
  }))
}

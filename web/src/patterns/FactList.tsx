import type { ReactNode } from 'react'

export interface Fact {
  label: string
  value: ReactNode
  tone?: 'warn'
  id?: string
}

export interface FactListProps {
  facts: Fact[]
}

export function FactList({ facts }: FactListProps) {
  return (
    <dl className="pattern-facts">
      {facts.map((fact, index) => (
        <div className="pattern-facts__row" key={`${index}:${fact.label}`}>
          <dt className="pattern-facts__label">{fact.label}</dt>
          <dd className="pattern-facts__value" id={fact.id} data-tone={fact.tone}>
            {fact.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

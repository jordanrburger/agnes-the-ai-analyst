import type { ReactNode } from 'react'

export interface Fact {
  label: string
  value: ReactNode
  tone?: 'warn' | 'danger'
  id?: string
  key?: string
}

export interface FactListProps {
  facts: Fact[]
  layout?: 'rows' | 'grid' | 'columns'
}

function rowKeys(facts: Fact[]): string[] {
  const seen = new Map<string, number>()
  return facts.map((fact) => {
    const base = fact.key ?? fact.label
    const count = seen.get(base) ?? 0
    seen.set(base, count + 1)
    return count === 0 ? base : `${base}#${count}`
  })
}

export function FactList({ facts, layout = 'rows' }: FactListProps) {
  const keys = rowKeys(facts)
  return (
    <dl className="pattern-facts" data-layout={layout}>
      {facts.map((fact, index) => (
        <div className="pattern-facts__row" key={keys[index]}>
          <dt className="pattern-facts__label">{fact.label}</dt>
          <dd className="pattern-facts__value" id={fact.id} data-tone={fact.tone}>
            {fact.value}
          </dd>
        </div>
      ))}
    </dl>
  )
}

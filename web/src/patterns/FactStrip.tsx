import { Tooltip, TooltipProvider } from '@keboola/design'
import type { ReactNode } from 'react'

export interface StripFact {
  label: string
  value: ReactNode
  hint?: ReactNode
  wide?: boolean
}

export interface FactStripProps {
  facts: StripFact[]
  label?: string
}

export function FactStrip({ facts, label }: FactStripProps) {
  if (facts.length === 0) return null
  return (
    <TooltipProvider>
      <dl className="fact-strip" aria-label={label}>
        {facts.map((fact) => (
          <div
            key={fact.label}
            className={fact.wide ? 'fact-strip__fact fact-strip__fact--wide' : 'fact-strip__fact'}
          >
            <dt>{fact.label}</dt>
            <dd>
              {fact.hint ? (
                <Tooltip tooltip={fact.hint} placement="bottom">
                  <span className="fact-strip__hinted" tabIndex={0}>
                    {fact.value}
                  </span>
                </Tooltip>
              ) : (
                fact.value
              )}
            </dd>
          </div>
        ))}
      </dl>
    </TooltipProvider>
  )
}

import { InlineStepGroup } from '@keboola/design'
import { useState } from 'react'
import type { ToolPart } from './model'
import { StepRow } from './StepRow'
import { runFooter, runLabel, runVariant } from './steps'
import { useNow } from './useNow'

export const StepRun = ({
  parts,
  live,
  recovered,
}: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
}) => {
  const running = live && parts.some((p) => p.state === 'input-available')
  const now = useNow(running)
  const [expanded, setExpanded] = useState(false)
  const label = runLabel(parts, live, now, recovered)
  const footer = runFooter(parts, live, recovered)
  return (
    <div className="tailwindcss-preflight tw:flex tw:flex-col tw:gap-1">
      <InlineStepGroup
        label={label}
        variant={runVariant(parts, live, recovered)}
        isExpanded={expanded}
        onToggle={() => setExpanded((open) => !open)}
        surface="var(--ds-surface)"
        aria-label={running ? `Working: ${label}` : `Steps: ${label}`}
      >
        {parts.map((part) => (
          <StepRow key={part.tool_use_id} part={part} live={live} now={now} />
        ))}
      </InlineStepGroup>
      {footer && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{footer}</p>}
    </div>
  )
}

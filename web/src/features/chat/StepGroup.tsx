import { InlineStepGroup } from '@keboola/design'
import { useState } from 'react'
import type { ToolPart } from './model'
import { useLookNext } from '../../patterns'
import { StepNotes } from './StepNotes'
import { StepRow } from './StepRow'
import { runLabel, runVariant } from './steps'
import { useNow } from './useNow'

export const StepGroup = ({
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
  const variant = runVariant(parts, live, recovered)
  const next = useLookNext()
  return (
    <div className="tailwindcss-preflight tw:flex tw:flex-col tw:gap-1">
      <InlineStepGroup
        label={label}
        variant={variant}
        statusMark={next && !live && variant === 'success' ? false : undefined}
        isExpanded={expanded}
        onToggle={() => setExpanded((open) => !open)}
        surface="var(--ds-surface)"
        aria-label={running ? `Working: ${label}` : `Steps: ${label}`}
      >
        {parts.map((part) => (
          <StepRow key={part.tool_use_id} part={part} live={live} now={now} />
        ))}
      </InlineStepGroup>
      <StepNotes parts={parts} live={live} recovered={recovered} running={running} />
    </div>
  )
}

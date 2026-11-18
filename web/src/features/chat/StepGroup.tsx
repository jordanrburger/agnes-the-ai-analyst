import { Button, InlineStepDetail, InlineStepGroup } from '@keboola/design'
import { ChevronDown } from '@keboola/design/icons'
import { useState } from 'react'
import type { ToolPart } from './model'
import { useLookNext } from '../../patterns'
import { StepNotes } from './StepNotes'
import { StepRow } from './StepRow'
import { hasFailedStep, runLabel, runVariant } from './steps'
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
  const stopped = variant === 'dismissed' && parts.some((part) => part.stopped)
  const next = useLookNext()
  const rows = parts.map((part) => (
    <StepRow key={part.tool_use_id} part={part} live={live} now={now} />
  ))
  return (
    <div className="tailwindcss-preflight tw:flex tw:flex-col tw:gap-1">
      {stopped ? (
        <section
          role="group"
          aria-label={`Steps: ${label}`}
          className="tw:flex tw:flex-col tw:gap-2"
        >
          <Button
            variant="inline"
            size="small"
            aria-expanded={expanded}
            onClick={() => setExpanded((open) => !open)}
          >
            {label}
            <ChevronDown aria-hidden size={14} className={expanded ? 'tw:rotate-180' : undefined} />
          </Button>
          {expanded && <InlineStepDetail>{rows}</InlineStepDetail>}
        </section>
      ) : (
        <InlineStepGroup
          label={label}
          variant={live && (running || parts.length > 1) ? 'processing' : variant}
          statusMark={
            (next && !live && variant === 'success') ||
            (!live && variant === 'success' && hasFailedStep(parts))
              ? false
              : undefined
          }
          isExpanded={expanded}
          onToggle={() => setExpanded((open) => !open)}
          surface="var(--ds-surface)"
          aria-label={running ? `Working: ${label}` : `Steps: ${label}`}
        >
          {rows}
        </InlineStepGroup>
      )}
      <StepNotes parts={parts} live={live} recovered={recovered} running={running} />
    </div>
  )
}

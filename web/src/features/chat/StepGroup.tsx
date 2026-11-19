import { Button, InlineStepDetail, InlineStepGroup } from '@keboola/design'
import { ChevronDown, Hand } from '@keboola/design/icons'
import { useState, type ReactNode } from 'react'
import type { ToolPart } from './model'
import { useLookNext } from '../../patterns'
import { StepNotes } from './StepNotes'
import { StepRow } from './StepRow'
import {
  groupFooter,
  hasFailedStep,
  runHeader,
  runLabel,
  runVariant,
  stepRowGroups,
  WAITING_FOR_OK,
} from './steps'
import { useNow } from './useNow'

export const StepGroup = ({
  parts,
  live,
  recovered,
  failed = false,
}: {
  parts: readonly ToolPart[]
  live: boolean
  recovered: boolean
  failed?: boolean
}) => {
  const running = live && parts.some((p) => p.state === 'input-available')
  const now = useNow(running)
  const [expanded, setExpanded] = useState(false)
  const label = runLabel(parts, live, now, recovered)
  const header = runHeader(parts, live, now, recovered)
  const variant = runVariant(parts, live, recovered)
  const stopped = variant === 'dismissed' && parts.some((part) => part.stopped)
  const waiting = running && header.label === WAITING_FOR_OK
  const next = useLookNext()
  const footer = failed ? null : groupFooter(parts, live, recovered)
  const rows = stepRowGroups(parts, live).flatMap((group) => {
    const [first] = group.parts
    return first
      ? [<StepRow key={group.key} part={first} repeats={group.parts} live={live} now={now} />]
      : []
  })
  const shownLabel: ReactNode = waiting ? (
    <span className="chat-process__waiting">
      <Hand aria-hidden size={14} />
      {WAITING_FOR_OK}
    </span>
  ) : header.problem && !failed ? (
    <>
      {header.label}
      {' · '}
      <span className="chat-process__problem">{header.problem}</span>
    </>
  ) : (
    label
  )
  const shownVariant = header.problem
    ? 'success'
    : live && (running || parts.length > 1)
      ? 'processing'
      : variant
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
          label={shownLabel}
          variant={shownVariant}
          statusMark={
            waiting ||
            header.problem !== '' ||
            (next && !live && variant === 'success') ||
            (!live && variant === 'success' && hasFailedStep(parts))
              ? false
              : undefined
          }
          isExpanded={expanded}
          onToggle={() => setExpanded((open) => !open)}
          surface="var(--ds-surface)"
          aria-label={running ? `Working: ${label}` : `Steps: ${label}`}
          footer={
            footer ? (
              <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{footer}</p>
            ) : undefined
          }
        >
          {rows}
        </InlineStepGroup>
      )}
      <StepNotes parts={parts} live={live} recovered={recovered} running={running} />
    </div>
  )
}

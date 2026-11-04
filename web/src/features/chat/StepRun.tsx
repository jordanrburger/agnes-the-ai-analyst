import { Button, InlineStepDetail, InlineStepGroup, Link } from '@keboola/design'
import { ChevronDown } from '@keboola/design/icons'
import { useState } from 'react'
import type { ToolPart } from './model'
import { useLookNext } from '../../patterns'
import { StepRow } from './StepRow'
import { runFooter, runLabel, runVariant } from './steps'
import { notConnectedTarget } from './toolText'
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
  const variant = runVariant(parts, live, recovered)
  const stopped = variant === 'dismissed' && parts.some((part) => part.stopped)
  const next = useLookNext()
  const connects = parts
    .map((p) => notConnectedTarget(p.result))
    .filter(
      (t, i, all): t is NonNullable<typeof t> =>
        t !== null && all.findIndex((o) => o?.href === t.href) === i,
    )
  const footer = runFooter(
    parts.filter((p) => notConnectedTarget(p.result) === null),
    live,
    recovered,
  )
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
          variant={variant}
          statusMark={next && !live && variant === 'success' ? false : undefined}
          isExpanded={expanded}
          onToggle={() => setExpanded((open) => !open)}
          surface="var(--ds-surface)"
          aria-label={running ? `Working: ${label}` : `Steps: ${label}`}
        >
          {rows}
        </InlineStepGroup>
      )}
      {!running &&
        connects.map((connect) => (
          <p key={connect.href} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {`${connect.label} isn't connected for you yet. `}
            <Link href={connect.href} target="_blank" rel="noopener">
              {`Connect ${connect.label}`}
            </Link>
          </p>
        ))}
      {footer && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{footer}</p>}
    </div>
  )
}

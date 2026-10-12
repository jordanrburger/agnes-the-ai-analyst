import { InlineStepGroup, InlineStepLabel } from '@keboola/design'
import { useEffect, useMemo, useState } from 'react'
import type { Step } from './events'
import { NodeHost } from './NodeHost'

const SLOW_MS = 2000

function seconds(ms: number) {
  return `${Math.max(1, Math.round(ms / 1000))}s`
}

function useNow(active: boolean) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [active])
  return now
}

function variantOf(step: Step) {
  if (step.state === 'running') return 'processing' as const
  if (step.state === 'error') return 'error' as const
  if (step.state === 'done') return 'success' as const
  return 'dismissed' as const
}

function StepRow({ step, now }: { step: Step; now: number }) {
  const [open, setOpen] = useState(false)
  const running = step.state === 'running'
  const label = running ? step.present : step.past
  const elapsed = running
    ? step.startedAt && now - step.startedAt >= SLOW_MS
      ? seconds(now - step.startedAt)
      : ''
    : step.elapsedMs && step.elapsedMs >= SLOW_MS
      ? seconds(step.elapsedMs)
      : ''
  const detailNodes = useMemo(
    () => [...(step.resultNode ? [step.resultNode] : []), ...(step.inputNodes ?? [])],
    [step.resultNode, step.inputNodes],
  )
  const hasDetail = detailNodes.length > 0
  return (
    <div className="transcript-step" data-state={step.state}>
      <InlineStepLabel variant={variantOf(step)}>
        <span className="transcript-step__label" title={step.tool}>
          {label}
        </span>
        {elapsed && <span className="transcript-step__meta">{elapsed}</span>}
        {step.state === 'stopped' && <span className="transcript-step__meta">did not finish</span>}
        {step.approval && <span className="transcript-step__approval">{step.approval}</span>}
        {step.connect && (
          <a className="transcript-step__connect" href={step.connect.href} target="_blank" rel="noopener">
            {step.connect.label}
          </a>
        )}
        {hasDetail && (
          <button
            type="button"
            className="transcript-step__toggle"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {open ? 'Hide details' : 'Details'}
          </button>
        )}
      </InlineStepLabel>
      {step.errorText && (
        <p className="transcript-step__error">
          <strong>Error</strong> {step.errorText}
        </p>
      )}
      {open && hasDetail && <NodeHost nodes={detailNodes} className="transcript-step__detail" />}
    </div>
  )
}

type Props = { steps: readonly Step[]; live: boolean; recovered: boolean }

export function RunGroup({ steps, live, recovered }: Props) {
  const running = steps.filter((s) => s.state === 'running')
  const failed = steps.filter((s) => s.state === 'error').length
  const now = useNow(running.length > 0)
  const [expanded, setExpanded] = useState(false)
  const [wasLive, setWasLive] = useState(live)
  if (wasLive !== live) {
    setWasLive(live)
    if (!live) setExpanded(false)
  }
  const active = running[running.length - 1]
  const n = steps.length

  let label: string
  if (active) {
    const since = active.startedAt ? now - active.startedAt : 0
    label = since >= SLOW_MS ? `${active.present} · ${seconds(since)}` : active.present
  } else if (n === 1 && steps[0]) {
    label = steps[0].past
  } else {
    label = `${n} steps`
    if (failed > 0 && !recovered) label += ` · ${failed} failed`
  }
  const outcomeUnknown = steps.length > 0 && steps.every((s) => s.state === 'unknown')
  const variant = active
    ? 'processing'
    : failed > 0 && !recovered
      ? 'error'
      : outcomeUnknown
        ? 'dismissed'
        : 'success'

  return (
    <InlineStepGroup
      label={label}
      variant={variant}
      isExpanded={expanded}
      onToggle={() => setExpanded(!expanded)}
      surface="var(--ds-surface)"
      aria-label={live && active ? `Working: ${active.present}` : `Steps: ${label}`}
      className="transcript-run"
    >
      {steps.map((step) => (
        <StepRow key={step.stepId} step={step} now={now} />
      ))}
    </InlineStepGroup>
  )
}

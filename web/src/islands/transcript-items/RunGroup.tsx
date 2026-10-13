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

function StepRow({ step, now, quietErrors }: { step: Step; now: number; quietErrors: boolean }) {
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
        {step.href ? (
          <a
            className="transcript-step__label transcript-step__link"
            href={step.href}
            title="Open your organization's definitions"
          >
            {label}
          </a>
        ) : (
          <span className="transcript-step__label" title={step.tool}>
            {label}
          </span>
        )}
        {elapsed && <span className="transcript-step__meta">{elapsed}</span>}
        {step.state === 'stopped' && <span className="transcript-step__meta">did not finish</span>}
        {step.approval && <span className="transcript-step__approval">{step.approval}</span>}
        {step.connect && (
          <a
            className="transcript-step__connect"
            href={step.connect.href}
            target="_blank"
            rel="noopener"
          >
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
            <span aria-hidden className="transcript-step__chevron">
              {open ? '▾' : '▸'}
            </span>
          </button>
        )}
      </InlineStepLabel>
      {step.errorText && (
        <p
          className={`transcript-step__error${quietErrors ? ' transcript-step__error--recovered' : ''}`}
        >
          {step.errorText}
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
  const stopped = steps.filter((s) => s.state === 'stopped').length
  const now = useNow(running.length > 0)
  const [expanded, setExpanded] = useState(false)
  const [touched, setTouched] = useState(false)
  const [wasLive, setWasLive] = useState(live)
  if (wasLive !== live) {
    setWasLive(live)
    if (!live && !touched) setExpanded(false)
  }
  const needsConnection = steps.find((s) => s.connect)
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
    const retried = steps.filter(
      (s, i) =>
        s.state === 'error' &&
        !s.connect &&
        steps.slice(i + 1).some((later) => later.tool === s.tool && later.state === 'done'),
    ).length
    const unretried = steps.filter((s) => s.state === 'error' && !s.connect).length - retried
    if (failed > 0 && !recovered) label += ` · ${failed} failed`
    else {
      if (retried > 0) label += ` · ${retried} retried`
      if (unretried > 0) label += ` · ${unretried} failed`
    }
    if (stopped > 0) label += ` · ${stopped} stopped`
  }
  const outcomeUnknown = steps.length > 0 && steps.every((s) => s.state === 'unknown')
  const variant = active
    ? 'processing'
    : failed > 0 && !recovered
      ? 'error'
      : outcomeUnknown || stopped > 0
        ? 'dismissed'
        : 'success'

  return (
    <div className="transcript-run-wrap">
      <InlineStepGroup
        label={label}
        variant={variant}
        isExpanded={expanded}
        onToggle={() => {
          setTouched(true)
          setExpanded(!expanded)
        }}
        surface="var(--ds-surface)"
        aria-label={live && active ? `Working: ${active.present}` : `Steps: ${label}`}
        className="transcript-run"
      >
        {steps.map((step) => (
          <StepRow key={step.stepId} step={step} now={now} quietErrors={recovered} />
        ))}
      </InlineStepGroup>
      {!live && !active && failed > 0 && !recovered && !needsConnection && (
        <p className="transcript-run__needs">
          {failed === n
            ? "These steps didn't work. If the answer is missing something, ask again."
            : "Some of these steps didn't work. If the answer is missing something, ask again."}
        </p>
      )}
      {needsConnection?.connect && !active && (
        <p className="transcript-run__needs">
          {needsConnection.errorText ?? 'A connection is missing.'}{' '}
          <a href={needsConnection.connect.href} target="_blank" rel="noopener">
            {needsConnection.connect.label}
          </a>
        </p>
      )}
    </div>
  )
}

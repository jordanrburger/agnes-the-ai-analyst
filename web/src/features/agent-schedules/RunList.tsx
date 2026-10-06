import { RowActions, type RowAction } from '../../patterns'
import { StatusBadge, runStatusTone } from './StatusBadge'
import type { AgentRun } from './types'

export interface RunListProps {
  runs: AgentRun[]
  isAdmin: boolean
  onRetry?: () => void
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

function duration(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return ''
  const s = Math.round(ms / 1000)
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`
}

function cost(usd: number | null | undefined): string {
  if (usd === null || usd === undefined) return ''
  return usd < 0.01 ? '<$0.01' : '$' + usd.toFixed(2)
}

export function runText(run: AgentRun): string {
  return (
    run.summary ||
    run.error_message ||
    run.attention_reason ||
    (run.status === 'failed' ? 'Failed with no message' : '')
  )
}

function runActions(run: AgentRun, isAdmin: boolean, onRetry?: () => void): RowAction[] {
  const waiting = run.status === 'needs_input' && run.asks_owner
  const transcript: RowAction[] = run.session_id
    ? [
        {
          label: waiting ? 'Answer in chat' : 'Open transcript',
          href: `/chat?session=${encodeURIComponent(run.session_id)}`,
        },
      ]
    : []
  if (waiting && run.trigger_ref) {
    return [
      {
        label: 'Edit the prompt',
        href: `/agents?open=${encodeURIComponent(run.agent_id)}&section=schedules&schedule=${encodeURIComponent(run.trigger_ref)}&focus=prompt`,
      },
      ...transcript,
    ]
  }
  const fix = run.fix
  if (!run.asks_owner || !fix || fix.kind === 'conversation' || fix.kind === 'agent') {
    return transcript
  }
  const short = fix.label.split(' — ')[0] ?? fix.label
  if (fix.kind === 'retry') {
    return onRetry
      ? [{ label: short, title: fix.label, onClick: onRetry }, ...transcript]
      : transcript
  }
  if (fix.href) return [{ label: short, href: fix.href, title: fix.label }, ...transcript]
  if (isAdmin) {
    return [
      {
        label: /daily AI budget/.test(fix.label)
          ? 'Raise the daily budget'
          : 'Open server settings',
        href: '/admin/server-config#cfg-s-chat',
        title: fix.label,
      },
      ...transcript,
    ]
  }
  return transcript
}

function adminNote(run: AgentRun, isAdmin: boolean): string | null {
  const fix = run.fix
  if (isAdmin || !run.asks_owner || !fix) return null
  if (run.status === 'needs_input' && run.trigger_ref) return null
  if (fix.kind === 'conversation' || fix.kind === 'agent' || fix.kind === 'retry' || fix.href) {
    return null
  }
  return fix.label
}

export function RunList({ runs, isAdmin, onRetry }: RunListProps) {
  return (
    <ul className="tw:flex tw:flex-col tw:gap-3">
      {runs.map((run) => {
        const note = adminNote(run, isAdmin)
        const text = runText(run)
        const metrics = [duration(run.duration_ms), cost(run.cost_usd)].filter(Boolean)
        return (
          <li key={run.id} className="tw:flex tw:flex-col tw:gap-1" data-run-id={run.id}>
            <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
              <StatusBadge tone={runStatusTone(run.status)}>{run.status}</StatusBadge>
              {run.started_at ? (
                <time dateTime={run.started_at}>{formatTime(run.started_at)}</time>
              ) : null}
              {metrics.map((m) => (
                <span key={m} className="tw:text-muted-foreground">
                  {m}
                </span>
              ))}
            </div>
            {text ? <div className="tw:break-words">{text}</div> : null}
            <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
              {run.cleared_by === 'later_success' && !run.asks_owner ? (
                <span className="tw:text-muted-foreground">Cleared by a later run</span>
              ) : null}
              {note ? <span className="tw:text-muted-foreground">{note}</span> : null}
              <RowActions actions={runActions(run, isAdmin, onRetry)} />
            </div>
          </li>
        )
      })}
    </ul>
  )
}

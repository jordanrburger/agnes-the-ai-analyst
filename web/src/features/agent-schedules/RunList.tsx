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

function RunFix({
  run,
  isAdmin,
  onRetry,
}: {
  run: AgentRun
  isAdmin: boolean
  onRetry?: () => void
}) {
  if (run.status === 'needs_input' && run.asks_owner && run.trigger_ref) {
    return (
      <a
        className="act-fix"
        href={`/agents?open=${encodeURIComponent(run.agent_id)}&section=schedules&schedule=${encodeURIComponent(run.trigger_ref)}&focus=prompt`}
      >
        Edit the prompt
      </a>
    )
  }
  const fix = run.fix
  if (!run.asks_owner || !fix || fix.kind === 'conversation' || fix.kind === 'agent') return null
  const short = fix.label.split(' — ')[0]
  if (fix.kind === 'retry') {
    if (!onRetry) return null
    return (
      <button type="button" className="act-fix act-fix--retry" title={fix.label} onClick={onRetry}>
        {short}
      </button>
    )
  }
  if (fix.href) {
    return (
      <a className="act-fix" href={fix.href} title={fix.label}>
        {short}
      </a>
    )
  }
  if (isAdmin) {
    return (
      <a className="act-fix" href="/admin/server-config#cfg-s-chat" title={fix.label}>
        {/daily AI budget/.test(fix.label) ? 'Raise the daily budget' : 'Open server settings'}
      </a>
    )
  }
  return <span className="act-fix act-fix--note">{fix.label}</span>
}

export function RunList({ runs, isAdmin, onRetry }: RunListProps) {
  return (
    <div className="act-runs-list">
      {runs.map((run) => {
        const waiting = run.status === 'needs_input' && run.asks_owner
        return (
          <div key={run.id} className="act-run" data-run-id={run.id}>
            <span className={'status-pill status-' + run.status}>{run.status}</span>
            <span className="act-when">
              {run.started_at ? (
                <time dateTime={run.started_at}>{formatTime(run.started_at)}</time>
              ) : null}
            </span>
            <span className="act-run-num">{duration(run.duration_ms)}</span>
            <span className="act-run-num">{cost(run.cost_usd)}</span>
            <span className="act-run-sum">{runText(run)}</span>
            <span className="act-run-tail">
              {run.cleared_by === 'later_success' && !run.asks_owner ? (
                <span className="act-run-nolink">Cleared by a later run</span>
              ) : null}
              <RunFix run={run} isAdmin={isAdmin} onRetry={onRetry} />
              {run.session_id ? (
                <a
                  className="act-run-link"
                  href={`/chat?session=${encodeURIComponent(run.session_id)}`}
                >
                  {waiting ? 'Answer in chat' : 'Open transcript'}
                </a>
              ) : null}
            </span>
          </div>
        )
      })}
    </div>
  )
}

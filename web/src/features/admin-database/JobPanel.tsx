import { Button, Progress } from '@keboola/design'
import type { DbJobStatus } from './types'

function stepLabel(job: DbJobStatus): string {
  const step = job.current_step ?? 'Starting…'
  if (!job.table_progress) return step
  const { current_table, tables_done, tables_total } = job.table_progress
  return `${step} — ${current_table} (${tables_done}/${tables_total})`
}

function errorMessage(job: DbJobStatus): string {
  const err = job.error
  if (!err) return 'unknown error'
  const step = typeof err.step === 'string' ? `${err.step}: ` : ''
  const message = typeof err.message === 'string' ? err.message : JSON.stringify(err)
  return `${step}${message}`
}

export interface JobPanelProps {
  job: DbJobStatus
  cancelling: boolean
  onCancel: () => void
}

export function JobPanel({ job, cancelling, onCancel }: JobPanelProps) {
  if (job.status === 'failed') {
    return (
      <div className="state-panel state-panel--danger" role="alert">
        Migration failed: {errorMessage(job)}
      </div>
    )
  }
  if (job.status === 'cancelled') {
    return (
      <div className="state-panel state-panel--warn">
        Migration cancelled — the backend reverted to its source.
      </div>
    )
  }
  if (job.status === 'success') {
    return <div className="state-panel state-panel--neutral">Migration complete.</div>
  }
  return (
    <div className="db-job-panel">
      <Progress value={job.progress_pct ?? 0} size="lg" />
      <p className="db-job-panel__step">{stepLabel(job)}</p>
      <Button type="button" variant="outline" disabled={cancelling} onClick={onCancel}>
        {cancelling ? 'Cancelling…' : 'Cancel migration'}
      </Button>
    </div>
  )
}

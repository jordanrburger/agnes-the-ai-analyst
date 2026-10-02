import { Button, ButtonGroup, Progress } from '@keboola/design'
import { Note, StateView } from '../../patterns'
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
    return <StateView state="failed" message={`Migration failed: ${errorMessage(job)}`} />
  }
  if (job.status === 'cancelled') {
    return <Note tone="warn">Migration cancelled — the backend reverted to its source.</Note>
  }
  if (job.status === 'success') {
    return <Note tone="neutral">Migration complete.</Note>
  }
  return (
    <>
      <Progress value={job.progress_pct ?? 0} size="lg" />
      <p>{stepLabel(job)}</p>
      <ButtonGroup>
        <Button type="button" variant="outline" disabled={cancelling} onClick={onCancel}>
          {cancelling ? 'Cancelling…' : 'Cancel migration'}
        </Button>
      </ButtonGroup>
    </>
  )
}

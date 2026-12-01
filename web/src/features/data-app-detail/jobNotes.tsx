import { Timestamp, type NoteItem } from '../../patterns'
import { outcomeLine } from './jobs'
import type { DataAppJob } from './types'

export const jobRunHref = (search: string, job: string, runId: string): string => {
  const params = new URLSearchParams(search)
  params.set('job', job)
  params.set('job_run', runId)
  return `?${params.toString()}#jobs`
}

const failedJobItem = (job: DataAppJob, search: string): NoteItem[] => {
  if (!job.last_run) return []
  const outcome = outcomeLine(job.last_run)
  const item: NoteItem = {
    id: `job-${job.name}`,
    tone: 'danger',
    title: `The last run of job ${job.name} failed`,
    detail: (
      <>
        <Timestamp value={job.last_run.started_at} />
        {outcome ? ` · ${outcome}` : null}
      </>
    ),
    action: { label: 'Show the run', href: jobRunHref(search, job.name, job.last_run.id) },
  }
  return [item]
}

export const failedJobItems = (jobs: DataAppJob[], search: string): NoteItem[] =>
  jobs.flatMap((job) => failedJobItem(job, search))

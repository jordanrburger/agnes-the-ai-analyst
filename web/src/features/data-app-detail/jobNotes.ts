import { relativeAgo, type NoteItem } from '../../patterns'
import { outcomeLine } from './jobs'
import { failedJobs } from './summaries'
import type { DataAppJob } from './types'

export const jobRunHref = (job: string, runId: string): string =>
  `?${new URLSearchParams({ job, job_run: runId }).toString()}#jobs`

const failedJobItem = (job: DataAppJob, now: Date): NoteItem[] => {
  if (!job.last_run) return []
  const item: NoteItem = {
    id: `job-${job.name}`,
    tone: 'danger',
    title: `The last run of job ${job.name} failed`,
    detail: [relativeAgo(job.last_run.started_at, now), outcomeLine(job.last_run)]
      .filter(Boolean)
      .join(' · '),
    action: { label: 'Show the run', href: jobRunHref(job.name, job.last_run.id) },
  }
  return [item]
}

export const failedJobItems = (jobs: DataAppJob[], now: Date): NoteItem[] =>
  failedJobs(jobs).flatMap((job) => failedJobItem(job, now))

import { relativeAgo, type NoteItem } from '../../patterns'
import { outcomeLine } from './jobs'
import type { DataAppJob } from './types'

export const jobRunHref = (job: string, runId: string): string =>
  `?${new URLSearchParams({ job, job_run: runId }).toString()}#jobs`

export const failedJobItems = (jobs: DataAppJob[], now: Date): NoteItem[] =>
  jobs.flatMap((job) =>
    job.last_run
      ? [
          {
            id: `job-${job.name}`,
            tone: 'danger' as const,
            title: `The last run of job ${job.name} failed`,
            detail: [relativeAgo(job.last_run.started_at, now), outcomeLine(job.last_run)]
              .filter(Boolean)
              .join(' · '),
            action: { label: 'Show the run', href: jobRunHref(job.name, job.last_run.id) },
          },
        ]
      : [],
  )

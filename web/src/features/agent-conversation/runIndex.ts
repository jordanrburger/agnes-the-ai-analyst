import type { AgentRun } from '../agents-list/api'
import { plainError } from '../agents-list/errors'
import { isFailed, runStuck } from '../agents-list/RunDrawer'
import {
  FINISHED_WORD,
  RUN_FILTER_WORDS,
  runStatus,
  STATUS_WORDS,
  type Facet,
  type RunReportKind,
} from '../../patterns'
import { plainPreview } from './plainPreview'
import { TASK_WAITING_END } from '../../patterns/statusWords'

export type ReportKind = RunReportKind
export type IndexRun = AgentRun & { headline?: string | null; report_kind?: ReportKind | null }

const awaitsPerson = (run: IndexRun) => run.status === 'running' && Boolean(run.awaits)

const AWAITS_WORDS = { answer: 'Needs your answer', approval: 'Needs your OK' } as const

export const runTone = (run: IndexRun) =>
  awaitsPerson(run)
    ? { tone: 'needs-you' as const, label: STATUS_WORDS['needs-you'] }
    : runStuck(run)
      ? { tone: 'stuck' as const, label: STATUS_WORDS.stuck }
      : runStatus(run.status, run.report_kind, run.end_reason)

const FILTER_WORDS: readonly string[] = [...RUN_FILTER_WORDS, FINISHED_WORD]

export const SCHEDULE_FACET = 'schedule'

export function runFacets(
  scheduleNames: readonly string[],
  nameOf: (run: IndexRun) => string | undefined,
): Facet<IndexRun>[] {
  const result: Facet<IndexRun> = {
    key: 'result',
    label: 'Result',
    values: (r) => [runTone(r).label].filter((word) => FILTER_WORDS.includes(word)),
    options: RUN_FILTER_WORDS,
    order: FILTER_WORDS,
  }
  if (scheduleNames.length < 2) return [result]
  return [
    {
      key: SCHEDULE_FACET,
      label: 'Schedule',
      values: (r) => {
        const name = nameOf(r)
        return name ? [name] : []
      },
      options: scheduleNames,
    },
    result,
  ]
}

export const RUN_FACETS: Facet<IndexRun>[] = runFacets([], () => undefined)

const firstSentence = (text: string) => {
  const flat = plainPreview(text)
  const end = flat.search(/[.!?](\s|$)/)
  return end === -1 ? flat : flat.slice(0, end + 1)
}

export function failureReason(run: Pick<AgentRun, 'error_message' | 'error_code'>): string {
  return plainError(run.error_message, run.error_code)?.text ?? 'It stopped before finishing'
}

export function runHeadline(run: IndexRun): string {
  if (run.status === 'running' && run.awaits) return AWAITS_WORDS[run.awaits]
  if (runStuck(run)) return STATUS_WORDS.stuck
  if (run.status === 'cancelled') return 'Stopped'
  if (isFailed(run.status)) return failureReason(run)
  if (run.status === 'succeeded' && run.end_reason === TASK_WAITING_END) return STATUS_WORDS.waiting
  if (run.headline) return plainPreview(run.headline)
  if (run.status === 'needs_input' && run.attention_reason)
    return plainPreview(run.attention_reason)
  if (run.summary) return firstSentence(run.summary)
  if (run.status === 'running' || run.status === 'queued') return 'Working on it'
  if (run.report_kind === 'none') return 'Nothing new'
  return FINISHED_WORD
}

export function runMoment(run: IndexRun): string | null {
  if (run.status === 'running' || run.status === 'queued') return run.started_at ?? null
  return run.finished_at ?? run.started_at ?? null
}

export function matchesTerm(run: IndexRun, term: string): boolean {
  const q = term.trim().toLowerCase()
  if (!q) return true
  return [run.headline, run.summary, isFailed(run.status) ? failureReason(run) : null].some((t) =>
    t?.toLowerCase().includes(q),
  )
}

export function runFoldKey(run: IndexRun): string | null {
  return isFailed(run.status) ? JSON.stringify([run.trigger_ref ?? null, failureReason(run)]) : null
}

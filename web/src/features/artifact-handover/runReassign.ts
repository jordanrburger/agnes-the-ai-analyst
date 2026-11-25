import { humanError } from '../../api/errorMessages'
import type { HandoverApi } from './api'
import type { ReassignRequest, ReassignResponse, ReassignResult, ReassignRun } from './types'

const BATCH = 100

function empty(): ReassignRun {
  return {
    moved: 0,
    alreadyOwned: 0,
    skipped: 0,
    failed: 0,
    remaining: null,
    results: [],
    unresolved: [],
  }
}

function add(run: ReassignRun, page: ReassignResponse, results: ReassignResult[], retried = 0) {
  run.moved += page.moved
  run.alreadyOwned += page.already_owned
  run.skipped += page.skipped - retried
  run.failed += page.failed
  run.remaining = page.remaining_owned
  run.results.push(...results)
}

async function drain(
  client: HandoverApi,
  request: ReassignRequest,
  run: ReassignRun,
  stopped: () => boolean,
) {
  let after: string | undefined
  for (;;) {
    if (stopped()) return
    const page = await client.reassign({
      from_user_id: request.from,
      new_owner_user_id: request.to,
      ...(after ? { after } : {}),
    })
    add(run, page, page.results)
    const next = page.next_after ?? undefined
    if (!next || next === after) return
    after = next
  }
}

async function explicit(
  client: HandoverApi,
  request: ReassignRequest,
  ids: string[],
  run: ReassignRun,
  stopped: () => boolean,
) {
  let pending = ids
  while (pending.length > 0) {
    run.unresolved = pending
    if (stopped()) return
    const chunk = pending.slice(0, BATCH)
    const page = await client.reassign({
      from_user_id: request.from,
      new_owner_user_id: request.to,
      artifact_ids: chunk,
    })
    const waiting = page.results.filter((result) => result.outcome === 'not_attempted')
    const stalled = waiting.length === chunk.length
    add(
      run,
      page,
      page.results.filter((result) => result.outcome !== 'not_attempted'),
      stalled ? 0 : waiting.length,
    )
    pending = [...waiting.map((result) => result.artifact_id), ...pending.slice(BATCH)]
    if (stalled) {
      run.results.push(...waiting)
      run.unresolved = pending
      run.error = 'The server stopped before it started on the rest. Run the reassign again.'
      return
    }
  }
  run.unresolved = []
}

export async function runReassign(
  client: HandoverApi,
  request: ReassignRequest,
  stopped: () => boolean = () => false,
): Promise<ReassignRun> {
  const run = empty()
  try {
    if (request.ids === null) await drain(client, request, run, stopped)
    else await explicit(client, request, request.ids, run, stopped)
  } catch (error) {
    run.error = humanError(error)
  }
  return run
}

const SKIPPED = new Set(['owner_changed', 'trashed', 'not_attempted'])

const LOST_ANSWER =
  'An earlier request lost its answer, so artifacts it moved may be missing from this list.'

export function mergeRuns(previous: ReassignRun, next: ReassignRun, drain: boolean): ReassignRun {
  const replaced = new Set(next.results.map((result) => result.artifact_id))
  const results = [
    ...previous.results.filter((result) => !replaced.has(result.artifact_id)),
    ...next.results,
  ]
  const count = (match: (outcome: string) => boolean) =>
    results.filter((result) => match(result.outcome)).length
  return {
    moved: count((outcome) => outcome === 'moved'),
    alreadyOwned: count((outcome) => outcome === 'already_owned'),
    skipped: count((outcome) => SKIPPED.has(outcome)),
    failed: count(
      (outcome) => outcome !== 'moved' && outcome !== 'already_owned' && !SKIPPED.has(outcome),
    ),
    remaining: next.remaining,
    results,
    unresolved: next.unresolved,
    error: next.error ?? (drain && previous.error ? LOST_ANSWER : undefined),
  }
}

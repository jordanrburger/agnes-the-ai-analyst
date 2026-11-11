import { humanError } from '../../api/errorMessages'
import type { HandoverApi } from './api'
import type { ReassignRequest, ReassignResponse, ReassignResult, ReassignRun } from './types'

const BATCH = 100

function empty(): ReassignRun {
  return { moved: 0, alreadyOwned: 0, skipped: 0, failed: 0, remaining: null, results: [] }
}

function add(run: ReassignRun, page: ReassignResponse, results: ReassignResult[], retried = 0) {
  run.moved += page.moved
  run.alreadyOwned += page.already_owned
  run.skipped += page.skipped - retried
  run.failed += page.failed
  run.remaining = page.remaining_owned
  run.results.push(...results)
}

async function drain(client: HandoverApi, request: ReassignRequest, run: ReassignRun) {
  let after: string | undefined
  for (;;) {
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
) {
  let pending = ids
  while (pending.length > 0) {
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
    if (stalled) {
      run.results.push(...waiting)
      run.error = 'The server stopped before it started on the rest. Run the reassign again.'
      return
    }
    pending = [...waiting.map((result) => result.artifact_id), ...pending.slice(BATCH)]
  }
}

export async function runReassign(
  client: HandoverApi,
  request: ReassignRequest,
): Promise<ReassignRun> {
  const run = empty()
  try {
    if (request.ids === null) await drain(client, request, run)
    else await explicit(client, request, request.ids, run)
  } catch (error) {
    run.error = humanError(error)
  }
  return run
}

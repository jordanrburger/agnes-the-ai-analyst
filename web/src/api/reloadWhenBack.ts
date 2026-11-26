import { sessionFetch } from './sessionExpiry'

const LONGEST_WAIT_MS = 10_000
const PROBE_TIMEOUT_MS = 5_000

let back: Promise<void> | null = null

const answers = async (): Promise<boolean> => {
  const abort = new AbortController()
  const timer = window.setTimeout(() => abort.abort(), PROBE_TIMEOUT_MS)
  try {
    return (await sessionFetch('/api/version', { cache: 'no-store', signal: abort.signal })).ok
  } catch {
    return false
  } finally {
    window.clearTimeout(timer)
  }
}

const pause = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms))

async function untilItAnswers(waitsSoFar: number): Promise<void> {
  for (let attempt = waitsSoFar; ; attempt += 1) {
    await pause(Math.min(1_000 * 2 ** attempt, LONGEST_WAIT_MS))
    if (await answers()) return
  }
}

export function serverIsBack(waitsSoFar = 0): Promise<void> {
  back ??= untilItAnswers(waitsSoFar).finally(() => {
    back = null
  })
  return back
}

export async function reloadWhenServerIsBack(): Promise<void> {
  await serverIsBack()
  window.location.reload()
}

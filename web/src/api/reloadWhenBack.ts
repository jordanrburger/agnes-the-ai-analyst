import { sessionFetch } from './sessionExpiry'

const LONGEST_WAIT_MS = 10_000
const GIVE_UP_AFTER_MS = 120_000

const answers = async (): Promise<boolean> => {
  try {
    return (await sessionFetch('/api/version', { cache: 'no-store' })).ok
  } catch {
    return false
  }
}

const pause = (ms: number) => new Promise<void>((resolve) => window.setTimeout(resolve, ms))

export async function reloadWhenServerIsBack(): Promise<void> {
  let waited = 0
  for (let attempt = 0; waited < GIVE_UP_AFTER_MS; attempt += 1) {
    if (await answers()) break
    const ms = Math.min(1_000 * 2 ** attempt, LONGEST_WAIT_MS)
    await pause(ms)
    waited += ms
  }
  window.location.reload()
}

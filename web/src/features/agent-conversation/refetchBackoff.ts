const MAX_BACKOFF_MS = 5 * 60_000

export const backoffMs = (baseMs: number, failures: number): number =>
  Math.min(baseMs * 2 ** Math.max(0, failures), MAX_BACKOFF_MS)

interface PollState {
  status: 'pending' | 'error' | 'success'
  errorUpdateCount: number
}

export const pollEvery =
  (baseMs: number | false) =>
  (query: { state: PollState }): number | false =>
    baseMs === false
      ? false
      : backoffMs(baseMs, query.state.status === 'error' ? query.state.errorUpdateCount : 0)

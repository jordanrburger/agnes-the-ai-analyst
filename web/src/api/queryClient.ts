import { MutationCache, QueryClient, type Query } from '@tanstack/react-query'
import { toast } from '../patterns/toast'
import { humanError } from './errorMessages'
import { ApiError, errorCode } from './errors'
import { serverIsBack } from './reloadWhenBack'

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: {
      errorShownInline?: boolean
      success?: string | ((data: unknown) => string | null) | { inPlace: true }
    }
  }
}

function successToastsOn(): boolean {
  if (typeof document === 'undefined') return false
  try {
    const text = document.getElementById('agnes-bootstrap')?.textContent
    if (!text) return false
    const parsed = JSON.parse(text) as { switches?: { mutation_success_toast?: unknown } }
    return parsed.switches?.mutation_success_toast === true
  } catch {
    return false
  }
}

const UNAVAILABLE_RETRIES = 12

const PROXY_RESTART_CODE = 'server_upgrading'
const FETCH_FAILED = /failed to fetch|networkerror|load failed/i

export const serverUnavailable = (error: unknown): boolean =>
  error instanceof ApiError
    ? [502, 503, 504].includes(error.status) &&
      (typeof error.body === 'string' || errorCode(error.body) === PROXY_RESTART_CODE)
    : error instanceof TypeError && FETCH_FAILED.test(error.message)

export const retryWhileServerIsAway = (failures: number, error: unknown): boolean =>
  serverUnavailable(error) && failures < UNAVAILABLE_RETRIES

const failedWhileAway = (query: Query): boolean =>
  query.state.status === 'error' && serverUnavailable(query.state.error)

export function reloadQueriesWhenServerIsBack(client: QueryClient): () => void {
  const cache = client.getQueryCache()
  const stillFailed = () => cache.findAll({ type: 'active', predicate: failedWhileAway }).length > 0
  let recovering = false
  const recover = async () => {
    for (let round = 0; round === 0 || stillFailed(); round += 1) {
      await serverIsBack(round)
      await client.refetchQueries({ type: 'active', predicate: failedWhileAway })
    }
    recovering = false
  }
  return cache.subscribe((event) => {
    if (recovering || event.type !== 'updated' || event.action.type !== 'error') return
    if (!serverUnavailable(event.action.error)) return
    recovering = true
    void recover()
  })
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        retry: (failures, error) => failures < (serverUnavailable(error) ? UNAVAILABLE_RETRIES : 1),
        retryDelay: (attempt, error) =>
          Math.min(1_000 * 2 ** attempt, serverUnavailable(error) ? 10_000 : 30_000),
        staleTime: 5_000,
      },
    },
    mutationCache: new MutationCache({
      onSuccess: (data, _variables, _context, mutation) => {
        const success = mutation.meta?.success
        const said = typeof success === 'function' ? success(data) : success
        if (typeof said === 'string' && successToastsOn()) toast.success(said)
      },
      onError: (error, _variables, _context, mutation) => {
        if (mutation.options.onError || mutation.meta?.errorShownInline) return
        toast.error(
          humanError(error),
          error instanceof ApiError
            ? undefined
            : { description: 'Try again. If it keeps failing, reload the page.' },
        )
      },
    }),
  })
}

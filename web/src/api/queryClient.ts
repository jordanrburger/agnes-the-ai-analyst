import { MutationCache, QueryClient } from '@tanstack/react-query'
import { toast } from '../patterns/toast'
import { humanError } from './errorMessages'
import { ApiError } from './errors'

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

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: 1, staleTime: 5_000 } },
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

import { MutationCache, QueryClient } from '@tanstack/react-query'
import { toast } from '../patterns/toast'
import { humanError } from './errorMessages'
import { ApiError } from './errors'

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: { errorShownInline?: boolean }
  }
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: 1, staleTime: 5_000 } },
    mutationCache: new MutationCache({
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

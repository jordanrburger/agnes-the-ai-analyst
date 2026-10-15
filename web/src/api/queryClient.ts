import { MutationCache, QueryClient } from '@tanstack/react-query'
import { toast } from '../patterns/toast'

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: { errorShownInline?: boolean }
  }
}

function failureText(error: unknown): string {
  const detail = error instanceof Error ? error.message : String(error)
  return detail ? `That did not work: ${detail}` : 'That did not work'
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: { queries: { retry: 1, staleTime: 5_000 } },
    mutationCache: new MutationCache({
      onError: (error, _variables, _context, mutation) => {
        if (mutation.options.onError || mutation.meta?.errorShownInline) return
        toast.error(failureText(error), {
          description: 'Try again. If it keeps failing, reload the page.',
        })
      },
    }),
  })
}

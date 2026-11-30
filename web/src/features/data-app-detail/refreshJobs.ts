import type { QueryClient } from '@tanstack/react-query'
import { JOBS_QUERY_KEY } from './keys'

export const refreshJobs = (queryClient: QueryClient, slug: string): Promise<void> =>
  queryClient.invalidateQueries({ queryKey: JOBS_QUERY_KEY(slug) })

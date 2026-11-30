import type { QueryClient } from '@tanstack/react-query'
import { AGENT_ACCESS_QUERY_KEY, JOBS_QUERY_KEY } from './keys'

export const refreshDeployedState = (queryClient: QueryClient, slug: string): Promise<void> =>
  Promise.all([
    queryClient.invalidateQueries({ queryKey: JOBS_QUERY_KEY(slug) }),
    queryClient.invalidateQueries({ queryKey: AGENT_ACCESS_QUERY_KEY(slug) }),
  ]).then(() => undefined)

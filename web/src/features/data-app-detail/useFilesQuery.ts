import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { dataAppDetailApi, filesUnavailableReason } from './api'
import { FILES_QUERY_KEY } from './keys'

export function useFilesQuery(api: ApiClient, slug: string, enabled = true) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const query = useQuery({
    queryKey: FILES_QUERY_KEY(slug),
    queryFn: () => client.files(slug),
    enabled,
    retry: (count, error) => filesUnavailableReason(error) === null && count < 1,
  })
  return { query, unavailableReason: filesUnavailableReason(query.error) }
}

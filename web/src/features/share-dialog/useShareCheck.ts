import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import type { CheckBody, ShareOutcome } from './outcome'

const SETTLE_MS = 350

export async function postShareCheck(
  api: ApiClient,
  id: string,
  body: CheckBody,
): Promise<ShareOutcome> {
  const { data, response } = await api.POST('/api/sharing/artifact/{artifact_id}/outcome', {
    params: { path: { artifact_id: id } },
    body,
  })
  if (!data) throw new Error(String(response.status))
  return data
}

export interface ShareCheck {
  data: ShareOutcome | undefined
  checking: boolean
  fresh: boolean
  failed: boolean
  retry: () => void
}

export function useShareCheck({
  id,
  body,
  revision,
  post,
}: {
  id: string
  body: CheckBody | null
  revision: string | number | null
  post: (id: string, body: CheckBody) => Promise<ShareOutcome>
}): ShareCheck {
  const wanted = body ? JSON.stringify([revision, body]) : null
  const [asked, setAsked] = useState<string | null>(null)
  useEffect(() => {
    const timer = window.setTimeout(() => setAsked(wanted), SETTLE_MS)
    return () => window.clearTimeout(timer)
  }, [wanted])
  const query = useQuery({
    queryKey: ['share-dialog', 'outcome', id, asked],
    queryFn: () => post(id, body ?? {}),
    enabled: asked !== null && asked === wanted,
    placeholderData: keepPreviousData,
    retry: false,
    gcTime: 0,
  })
  const settled = asked === wanted
  const checking = wanted !== null && (query.isFetching || !settled)
  return {
    data: wanted === null ? undefined : query.data,
    checking,
    fresh: wanted !== null && settled && query.isSuccess && !query.isPlaceholderData && !checking,
    failed: wanted !== null && settled && query.isError && query.error.message !== '404',
    retry: () => {
      if (wanted !== null) void query.refetch()
    },
  }
}

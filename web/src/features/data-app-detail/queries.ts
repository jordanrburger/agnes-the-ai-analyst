import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { dataAppDetailApi } from './api'
import {
  AGENT_ACCESS_QUERY_KEY,
  ALERTS_QUERY_KEY,
  JOBS_QUERY_KEY,
  SECRETS_QUERY_KEY,
  TABLES_QUERY_KEY,
} from './keys'

const JOBS_POLL_MS = 5000

const useClient = (api: ApiClient) => useMemo(() => dataAppDetailApi(api), [api])

export const useAgentAccessQuery = (api: ApiClient, slug: string, enabled = true) => {
  const client = useClient(api)
  return useQuery({
    queryKey: AGENT_ACCESS_QUERY_KEY(slug),
    queryFn: () => client.agentAccess(slug),
    enabled,
    retry: false,
  })
}

export const useSecretsQuery = (api: ApiClient, slug: string, enabled = true) => {
  const client = useClient(api)
  return useQuery({
    queryKey: SECRETS_QUERY_KEY(slug),
    queryFn: () => client.secrets(slug),
    enabled,
  })
}

export const useTablesQuery = (api: ApiClient, slug: string, enabled = true) => {
  const client = useClient(api)
  return useQuery({
    queryKey: TABLES_QUERY_KEY(slug),
    queryFn: () => client.tables(slug),
    enabled,
  })
}

export const useJobsQuery = (api: ApiClient, slug: string, enabled = true) => {
  const client = useClient(api)
  return useQuery({
    queryKey: JOBS_QUERY_KEY(slug),
    queryFn: () => client.jobs(slug),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.data.some((job) => job.last_run?.status === 'running')
        ? JOBS_POLL_MS
        : false,
  })
}

export const useAlertsQuery = (api: ApiClient, slug: string, enabled = true) =>
  useQuery({
    queryKey: ALERTS_QUERY_KEY(slug),
    queryFn: () => unwrap(api.GET('/api/data-apps/{slug}/alerts', { params: { path: { slug } } })),
    enabled,
    retry: false,
  })

import { useInfiniteQuery, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { fetchAgentDetail } from '../agents-list/agentQueries'
import { autonomyApi } from './autonomyApi'
import {
  approvalGroups,
  execFormFrom,
  execPending,
  execRequest,
  focusedTool,
  knownKeys,
  mutationError,
  parseAgentFacts,
  sameSet,
  type AgentFacts,
  type ApprovalItem,
  type ExecForm,
  type FailedSection,
  type RunReview,
  type Runtime,
} from './autonomyModel'

export interface AutonomyTarget {
  id: string
  slug: string
}

export const autonomyKey = (agentId: string, part: string) =>
  ['agent-builder', 'autonomy', agentId, part] as const

export interface FocusState {
  item: ApprovalItem | null
  missing: string | null
}

function useApprovals(
  client: ReturnType<typeof autonomyApi>,
  target: AutonomyTarget | null,
  focusTool?: string,
) {
  const id = target?.id ?? ''
  const queryClient = useQueryClient()
  const tools = useQuery({
    queryKey: ['agent-builder', 'passthrough-tools'],
    queryFn: client.tools,
    enabled: !!target,
  })
  const data = useQuery({
    queryKey: autonomyKey(id, 'approvals'),
    queryFn: () => client.approvals(id),
    enabled: !!target,
    retry: false,
  })
  const [working, setWorking] = useState<{ id: string; keys: string[]; base: string[] } | null>(
    null,
  )
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [query, setQuery] = useState('')
  const [focus, setFocus] = useState<{ id: string; state: FocusState } | null>(null)

  const saved = data.data?.approvals
  const own = working?.id === id ? working : null
  const keys =
    own && !(own.base !== saved && sameSet(own.keys, own.base)) ? own.keys : (saved ?? null)
  const dirty = !!saved && !!keys && !sameSet(keys, saved)

  useEffect(() => {
    if (!focusTool || !data.data || focus?.id === id) return
    const item = focusedTool(focusTool, data.data.available) ?? null
    setFocus({ id, state: { item, missing: item ? null : focusTool } })
    if (item?.kind === 'agnes') setQuery(item.label)
  }, [focusTool, data.data, focus, id])

  const toolSource = useMemo(() => {
    const map: Record<string, string> = {}
    for (const tool of tools.data ?? []) map[tool.tool_id] = tool.source_id
    return map
  }, [tools.data])
  const groups = useMemo(
    () => approvalGroups(data.data?.available ?? [], toolSource),
    [data.data, toolSource],
  )
  const known = useMemo(() => knownKeys(data.data?.available ?? [], groups), [data.data, groups])

  const set = (next: string[]) => {
    setWorking({ id, keys: next, base: saved ?? [] })
    setMessage('')
  }
  const toggle = (key: string) => {
    if (!keys) return
    set(keys.includes(key) ? keys.filter((k) => k !== key) : [...keys, key])
  }
  const save = async (): Promise<boolean> => {
    if (!keys) return true
    setBusy(true)
    setMessage('')
    try {
      const fresh = await client.saveApprovals(id, keys)
      queryClient.setQueryData(autonomyKey(id, 'approvals'), fresh)
      setWorking(null)
      return true
    } catch (failure) {
      setMessage(mutationError(failure, 'Could not save the approvals — try again.'))
      return false
    } finally {
      setBusy(false)
    }
  }
  return {
    data: data.data,
    error: data.error,
    keys,
    dirty,
    busy,
    message,
    query,
    setQuery,
    groups,
    stale: keys ? keys.filter((key) => !known.has(key)) : [],
    focus: focus?.id === id ? focus.state : null,
    toggle,
    revert: () => saved && set([...saved]),
    clearStale: () => keys && set(keys.filter((key) => known.has(key))),
    save,
  }
}

function useExecution(
  client: ReturnType<typeof autonomyApi>,
  target: AutonomyTarget | null,
  savedRuntime: Runtime | undefined,
  savedRunReview: RunReview | undefined,
  onFacts: (patch: { runtime?: Runtime; runReview?: RunReview }) => void,
) {
  const id = target?.id ?? ''
  const queryClient = useQueryClient()
  const data = useQuery({
    queryKey: autonomyKey(id, 'execution'),
    queryFn: () => client.execution(id),
    enabled: !!target,
    retry: false,
  })
  const runtime = savedRuntime ?? 'sandbox'
  const runReview = savedRunReview ?? 'off'
  const baseline = useMemo(
    () => (data.data ? execFormFrom(data.data.profile, runtime, runReview) : null),
    [data.data, runtime, runReview],
  )
  const [form, setFormState] = useState<{ id: string; form: ExecForm } | null>(null)
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const current = form?.id === id ? form.form : baseline
  const dirty = !!current && !!baseline && execPending(current, baseline)

  const setForm = (next: ExecForm) => {
    setFormState({ id, form: next })
  }
  const save = async (): Promise<boolean> => {
    if (!current) return true
    const request = execRequest(current)
    if (request.error !== undefined) {
      setMessage(request.error)
      return false
    }
    setBusy(true)
    setMessage('')
    try {
      const fresh = await client.saveExecution(id, request.body)
      queryClient.setQueryData(autonomyKey(id, 'execution'), fresh)
      if (current.runtime !== runtime) {
        try {
          onFacts({ runtime: await client.saveRuntime(id, current.runtime) })
        } catch (failure) {
          setFormState({
            id,
            form: {
              ...execFormFrom(fresh.profile, runtime, runReview),
              runtime: current.runtime,
              runReview: current.runReview,
            },
          })
          setMessage(
            mutationError(
              failure,
              'The limits were saved, but the runtime could not be changed — try again.',
            ),
          )
          return false
        }
      }
      if (current.runReview !== runReview) {
        try {
          onFacts({ runReview: await client.saveRunReview(id, current.runReview) })
        } catch (failure) {
          setFormState({
            id,
            form: {
              ...execFormFrom(fresh.profile, current.runtime, runReview),
              runReview: current.runReview,
            },
          })
          setMessage(
            mutationError(
              failure,
              'The other settings were saved, but the answer review could not be changed — try again.',
            ),
          )
          return false
        }
      }
      setFormState(null)
      return true
    } catch (failure) {
      setMessage(mutationError(failure, 'Could not save the execution settings — try again.'))
      return false
    } finally {
      setBusy(false)
    }
  }
  return {
    data: data.data,
    error: data.error,
    form: current,
    runtime,
    runReview,
    dirty,
    busy,
    message,
    setForm: (next: ExecForm) => {
      setForm(next)
      setMessage('')
    },
    revert: () => {
      setFormState(null)
      setMessage('')
    },
    reset: () => {
      setForm(execFormFrom(null, 'sandbox'))
      setMessage('')
    },
    save,
  }
}

export function useAutonomy(
  api: ApiClient,
  target: AutonomyTarget | null,
  focusTool?: string,
  factsId = target?.id ?? '',
) {
  const client = useMemo(() => autonomyApi(api), [api])
  const queryClient = useQueryClient()
  const id = target?.id ?? ''
  const slug = target?.slug ?? ''
  const facts = useQuery({
    queryKey: autonomyKey(factsId, 'facts'),
    queryFn: async () => parseAgentFacts(await fetchAgentDetail(queryClient, api, factsId)),
    enabled: !!factsId,
  })
  const triggers = useQuery({
    queryKey: autonomyKey(id, 'triggers'),
    queryFn: () => client.triggers(slug),
    enabled: !!target,
    retry: false,
  })
  const credentials = useQuery({
    queryKey: autonomyKey(id, 'credentials'),
    queryFn: () => client.credentials(id),
    enabled: !!target,
    retry: false,
  })
  const runs = useInfiniteQuery({
    queryKey: autonomyKey(id, 'runs'),
    queryFn: ({ pageParam }) => client.runs(slug, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (page) => (page.has_more && page.next_cursor ? page.next_cursor : undefined),
    enabled: !!target,
    retry: false,
  })
  const approvals = useApprovals(client, target, focusTool)
  const execution = useExecution(
    client,
    target,
    facts.data?.runtime,
    facts.data?.runReview,
    (patch) => {
      queryClient.setQueryData<AgentFacts>(autonomyKey(factsId, 'facts'), (current) =>
        current ? { ...current, ...patch } : current,
      )
    },
  )

  const pending: FailedSection[] = [
    ...(approvals.dirty ? [{ key: 'approvals', title: 'Unattended approvals' }] : []),
    ...(execution.dirty ? [{ key: 'execution', title: 'Execution' }] : []),
  ]

  const commit = async (): Promise<FailedSection[]> => {
    const failed: FailedSection[] = []
    if (approvals.dirty && !(await approvals.save()))
      failed.push({ key: 'approvals', title: 'Unattended approvals' })
    if (execution.dirty && !(await execution.save()))
      failed.push({ key: 'execution', title: 'Execution' })
    return failed
  }

  const customized =
    (triggers.data?.length ?? 0) > 0 ||
    (approvals.keys?.length ?? 0) > 0 ||
    (credentials.data?.length ?? 0) > 0 ||
    !!execution.data?.profile ||
    facts.data?.runtime === 'tools' ||
    (facts.data?.runReview ?? 'off') !== 'off'

  return {
    api,
    client,
    target,
    facts,
    triggers,
    credentials,
    runs,
    approvals,
    execution,
    pending,
    commit,
    customized,
  }
}

export type Autonomy = ReturnType<typeof useAutonomy>

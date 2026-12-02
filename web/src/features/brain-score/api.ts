import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import type { components } from '../../api/schema'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'
import type { TranscriptEvent } from '../../patterns/TranscriptView'

type Schemas = components['schemas']

export type BrainScoreSummary = Schemas['BrainScoreSummaryOut']
export type SetRow = Schemas['BrainScoreSetRowOut']
export type SetDetail = Schemas['BrainScoreSetDetailOut']
export type SetQuestion = Schemas['BrainScoreQuestionOut']
export type SetPersona = Schemas['BrainScorePersonaOut']
export type RunRow = Schemas['BrainScoreRunOut']
export type RunDetail = Schemas['BrainScoreRunDetailOut']
export type GridCell = RunDetail['grid'][number]
export type AttemptDetail = Schemas['BrainScoreAttemptOut']
export type DefinitionOption = Schemas['BrainScoreDefinitionListOut']['data'][number]
export type Person = Schemas['BrainScorePeopleListOut']['data'][number]
export type RunPlan = Schemas['BrainScoreRunPlanOut']
export type DriftDecision = Schemas['BrainScoreDriftDecisionIn']['action']

export interface AttemptTool {
  tool: string
  ok: boolean
  ids: Record<string, string>
  params: Record<string, unknown>
  terms: string[]
}

export interface AttemptDrift {
  label?: string
  old_value?: string
  new_value?: string
  new_value_text: string
  unit?: string | null
  period?: string | null
  kind: 'certified_query' | 'metric'
  definition_name: string
  returned_text: string
}

export type ReviewSent = Schemas['BrainScoreReviewOut']
export type Diagnosis = Schemas['BrainScoreDiagnosisOut']

export const brainScoreAvailable = (bootstrap: Pick<Bootstrap, 'switches' | 'user'>): boolean =>
  bootstrap.user.is_admin === true &&
  bootstrap.switches?.knowledge === true &&
  bootstrap.switches?.brain_score === true

export const brainScoreKeys = {
  all: ['brain-score'] as const,
  summary: ['brain-score', 'summary'] as const,
  sets: (archived: boolean) => ['brain-score', 'sets', archived] as const,
  set: (id: string) => ['brain-score', 'set', id] as const,
  run: (id: string) => ['brain-score', 'run', id] as const,
  attempt: (id: string) => ['brain-score', 'attempt', id] as const,
  definitions: (term: string) => ['brain-score', 'definitions', term] as const,
  people: (term: string) => ['brain-score', 'people', term] as const,
}

export const SETS_PREFIX = ['brain-score', 'sets'] as const
export const ATTEMPTS_PREFIX = ['brain-score', 'attempt'] as const

const isOpenAttempt = (status: string | undefined): boolean =>
  status === 'pending' || status === 'running'

export const isActiveRun = (status: string): boolean => status === 'queued' || status === 'running'

const SETTLE_MS = 120_000

const settling = (data: RunDetail | undefined): boolean => {
  if (!data?.run.finished_at) return false
  if (Date.now() - Date.parse(data.run.finished_at) > SETTLE_MS) return false
  return data.grid.some(
    (cell) => cell.status === 'running' || (cell.status === 'waiting' && cell.attempt_id !== null),
  )
}

export function useBrainScoreSummary(
  api: ApiClient,
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>,
) {
  return useQuery({
    queryKey: brainScoreKeys.summary,
    queryFn: (): Promise<BrainScoreSummary | null> =>
      unwrap(api.GET('/api/admin/brain-score/summary')),
    enabled: brainScoreAvailable(bootstrap),
    staleTime: 60_000,
  })
}

export function useSets(api: ApiClient, archived: boolean) {
  return useQuery({
    queryKey: brainScoreKeys.sets(archived),
    queryFn: () =>
      unwrap(api.GET('/api/admin/brain-score/sets', { params: { query: { archived } } })).then(
        (body) => body.data,
      ),
  })
}

export function useSet(api: ApiClient, setId: string) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: brainScoreKeys.set(setId),
    queryFn: (): Promise<SetDetail> =>
      unwrap(
        api.GET('/api/admin/brain-score/sets/{set_id}', { params: { path: { set_id: setId } } }),
      ),
  })
  const shown = query.data?.runs.length ?? 0
  const active = Boolean(query.data?.runs.some((r) => isActiveRun(r.status)))
  const runs = useQuery({
    queryKey: [...brainScoreKeys.set(setId), 'runs', shown],
    queryFn: () =>
      unwrap(
        api.GET('/api/admin/brain-score/sets/{set_id}/runs', {
          params: { path: { set_id: setId }, query: { limit: Math.max(shown, 1) } },
        }),
      ).then((body) => body.data),
    enabled: active,
    refetchInterval: active ? 3000 : false,
  })
  useEffect(() => {
    const polled = runs.data
    const cached = queryClient.getQueryData<SetDetail>(brainScoreKeys.set(setId))
    if (!polled || !cached) return
    if (runStates(polled) !== runStates(cached.runs)) {
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.set(setId), exact: true })
      return
    }
    queryClient.setQueryData<SetDetail>(brainScoreKeys.set(setId), { ...cached, runs: polled })
  }, [runs.data, setId, queryClient])
  return query
}

function runStates(runs: { id: string; status: string }[]): string {
  return runs.map((r) => `${r.id}:${r.status}`).join(',')
}

export function useRun(api: ApiClient, runId?: string) {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: brainScoreKeys.run(runId ?? ''),
    queryFn: (): Promise<RunDetail> =>
      unwrap(
        api.GET('/api/admin/brain-score/runs/{run_id}', { params: { path: { run_id: runId! } } }),
      ),
    enabled: Boolean(runId),
    refetchInterval: (q) =>
      isActiveRun(q.state.data?.run.status ?? '') || settling(q.state.data) ? 3000 : false,
  })
  const status = query.data?.run.status
  const setId = query.data?.run.set_id
  const cost = query.data?.run.cost_usd ?? null
  const previous = useRef<string | undefined>(undefined)
  const settledCost = useRef<number | null | undefined>(undefined)
  useEffect(() => {
    const was = previous.current
    previous.current = status
    const costWas = settledCost.current
    settledCost.current = status && !isActiveRun(status) ? cost : undefined
    const ended = Boolean(was && status && isActiveRun(was) && !isActiveRun(status))
    const settledLater =
      costWas !== undefined && settledCost.current !== undefined && costWas !== cost
    if ((ended || settledLater) && setId) {
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.set(setId) })
      void queryClient.invalidateQueries({ queryKey: SETS_PREFIX })
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.summary })
    }
    if (ended) {
      void queryClient.invalidateQueries({ queryKey: ATTEMPTS_PREFIX })
    }
  }, [status, cost, setId, queryClient])
  return query
}

export function useAttempt(api: ApiClient, attemptId?: string) {
  return useQuery({
    queryKey: brainScoreKeys.attempt(attemptId ?? ''),
    queryFn: (): Promise<AttemptDetail> =>
      unwrap(
        api.GET('/api/admin/brain-score/attempts/{attempt_id}', {
          params: { path: { attempt_id: attemptId! } },
        }),
      ),
    enabled: Boolean(attemptId),
    refetchInterval: (q) => (isOpenAttempt(q.state.data?.status) ? 3000 : false),
  })
}

export const attemptTools = (attempt: AttemptDetail): AttemptTool[] | null =>
  Array.isArray(attempt.tools) ? (attempt.tools as unknown as AttemptTool[]) : null

export const attemptDrift = (attempt: AttemptDetail): AttemptDrift | null =>
  attempt.drift ? (attempt.drift as unknown as AttemptDrift) : null

export const attemptTranscript = (attempt: AttemptDetail): TranscriptEvent[] | null =>
  Array.isArray(attempt.transcript) ? (attempt.transcript as unknown as TranscriptEvent[]) : null

export function sendToReview(api: ApiClient, attemptId: string): Promise<ReviewSent> {
  return unwrap(
    api.POST('/api/admin/brain-score/attempts/{attempt_id}/review', {
      params: { path: { attempt_id: attemptId } },
    }),
  )
}

export function decideDrift(
  api: ApiClient,
  attemptId: string,
  action: DriftDecision,
  expectationVersion: number,
) {
  return unwrap(
    api.POST('/api/admin/brain-score/attempts/{attempt_id}/drift', {
      params: { path: { attempt_id: attemptId } },
      body: { action, expectation_version: expectationVersion },
    }),
  )
}

export function useDefinitions(api: ApiClient, term: string) {
  const q = term.trim()
  return useQuery({
    queryKey: brainScoreKeys.definitions(q),
    queryFn: () =>
      unwrap(api.GET('/api/admin/brain-score/definitions', { params: { query: { q } } })).then(
        (body) => ({ options: body.data, approvedOnly: body.approved_only }),
      ),
    enabled: q.length >= 2,
    placeholderData: keepPreviousData,
  })
}

export function peopleQuery(api: ApiClient, term: string) {
  const q = term.trim()
  return {
    queryKey: brainScoreKeys.people(q),
    queryFn: (): Promise<Person[]> =>
      unwrap(api.GET('/api/admin/brain-score/people', { params: { query: { q } } })).then(
        (body) => body.data,
      ),
  }
}

export function usePeople(api: ApiClient, term: string) {
  return useQuery({ ...peopleQuery(api, term), placeholderData: keepPreviousData })
}

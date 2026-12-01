import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import type { components } from '../../api/schema'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'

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

export const isActiveRun = (status: string): boolean => status === 'queued' || status === 'running'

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
  return useQuery({
    queryKey: brainScoreKeys.set(setId),
    queryFn: (): Promise<SetDetail> =>
      unwrap(
        api.GET('/api/admin/brain-score/sets/{set_id}', { params: { path: { set_id: setId } } }),
      ),
  })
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
    refetchInterval: (q) => (isActiveRun(q.state.data?.run.status ?? '') ? 3000 : false),
  })
  const status = query.data?.run.status
  const setId = query.data?.run.set_id
  const previous = useRef<string | undefined>(undefined)
  useEffect(() => {
    const was = previous.current
    previous.current = status
    if (was && status && isActiveRun(was) && !isActiveRun(status) && setId) {
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.set(setId) })
      void queryClient.invalidateQueries({ queryKey: SETS_PREFIX })
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.summary })
    }
  }, [status, setId, queryClient])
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
  })
}

export function useDefinitions(api: ApiClient, term: string) {
  const q = term.trim()
  return useQuery({
    queryKey: brainScoreKeys.definitions(q),
    queryFn: () =>
      unwrap(api.GET('/api/admin/brain-score/definitions', { params: { query: { q } } })).then(
        (body) => body.data,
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

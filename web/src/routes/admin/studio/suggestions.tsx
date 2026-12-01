import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../../patterns/toast'
import { ExclusiveFacetFilter, IndexPage, type ExclusiveFacet } from '../../../patterns'
import { studioSuggestionsApi } from '../../../features/studio-suggestions/api'
import {
  locateHandledStatus,
  suggestionRowClassName,
} from '../../../features/studio-suggestions/target'
import {
  SUGGESTION_COLUMNS,
  suggestionCard,
  suggestionRowActions,
} from '../../../features/studio-suggestions/columns'
import type {
  AuthoringSuggestion,
  SuggestionStatus,
} from '../../../features/studio-suggestions/types'
import { humanError } from '../../../api/errorMessages'
import { termParams, useUrlSearchTerm } from '../../../patterns/listState'
import { brandNames } from '../../../brand'
import { useValidatedSearch } from '../../../useValidatedSearch'

const SUBJECT =
  'Proposals submitted by non-admins from the authoring studio. Approve or reject each.'

const STATUS_FACET: ExclusiveFacet = {
  key: 'status',
  label: 'Filter by status',
  options: [
    { value: 'pending', label: 'Pending' },
    { value: 'approved', label: 'Approved' },
    { value: 'rejected', label: 'Rejected' },
  ],
  defaultValue: 'pending',
}

const QUERY_BASE = ['authoring-suggestions'] as const

const approveTarget = (id: string) => 'approve:' + id
const rejectTarget = (id: string) => 'reject:' + id
const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

function validateSearch(raw: Record<string, unknown>): { suggestion?: string; q?: string } {
  return {
    ...(typeof raw.suggestion === 'string' && raw.suggestion !== ''
      ? { suggestion: raw.suggestion }
      : {}),
    ...termParams(raw, ['q']),
  }
}

export const Route = createFileRoute('/admin/studio/suggestions')({
  validateSearch,
  component: StudioSuggestionsRoute,
})

function StudioSuggestionsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => studioSuggestionsApi(api), [api])
  const { suggestion: targetId = '' } = useValidatedSearch(Route)
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<SuggestionStatus>('pending')
  // One entry per write in flight, so approving one row does not disable
  // another's buttons — React Query's own `isPending` reports only the most
  // recent mutation call (see mcp-sources.tsx for the same reasoning).
  const [writing, setWriting] = useState<readonly string[]>([])
  const { term, setTerm } = useUrlSearchTerm()
  const beginWrite = (target: string) => setWriting((current) => [...current, target])
  const endWrite = (target: string) => setWriting((current) => without(current, target))

  const suggestions = useQuery({
    queryKey: [...QUERY_BASE, status],
    queryFn: () => client.list(status),
  })

  const missingFromPending =
    Boolean(targetId) &&
    status === 'pending' &&
    Boolean(suggestions.data) &&
    !suggestions.data?.some((s) => s.id === targetId)
  const located = useQuery({
    queryKey: [...QUERY_BASE, 'locate', targetId],
    queryFn: () => locateHandledStatus(client.list, targetId),
    enabled: missingFromPending,
  })
  const appliedTarget = useRef('')
  useEffect(() => {
    if (!located.data || appliedTarget.current === targetId) return
    appliedTarget.current = targetId
    setStatus(located.data)
  }, [located.data, targetId])

  useEffect(() => {
    if (!targetId || !suggestions.data?.some((s) => s.id === targetId)) return
    document
      .querySelector('.index-row--target, .index-card--target')
      ?.scrollIntoView?.({ block: 'center' })
  }, [targetId, suggestions.data])

  useEffect(() => {
    if (suggestions.error) toast('Failed to load: ' + humanError(suggestions.error), 'error')
  }, [suggestions.error])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_BASE })

  const approve = useMutation({
    onMutate: (s: AuthoringSuggestion) => beginWrite(approveTarget(s.id)),
    onSettled: (_result, _error, s: AuthoringSuggestion) => endWrite(approveTarget(s.id)),
    mutationFn: (s: AuthoringSuggestion) => client.approve(s.id),
    onSuccess: (_result, s: AuthoringSuggestion) => {
      toast(`Approved: ${s.id}`, 'success')
      return invalidate()
    },
    onError: (e: Error) => toast(`Failed: ${humanError(e)}`, 'error'),
  })

  const reject = useMutation({
    onMutate: (s: AuthoringSuggestion) => beginWrite(rejectTarget(s.id)),
    onSettled: (_result, _error, s: AuthoringSuggestion) => endWrite(rejectTarget(s.id)),
    mutationFn: (s: AuthoringSuggestion) => client.reject(s.id),
    onSuccess: (_result, s: AuthoringSuggestion) => {
      toast(`Rejected: ${s.id}`, 'success')
      return invalidate()
    },
    onError: (e: Error) => toast(`Failed: ${humanError(e)}`, 'error'),
  })

  return (
    <IndexPage
      header={{
        eyebrow: `${brandNames(bootstrap.instance).full} Studio`,
        title: 'Studio suggestions',
        subtitle: SUBJECT,
      }}
      filter={
        <ExclusiveFacetFilter
          facet={STATUS_FACET}
          value={status}
          onChange={(next) => setStatus(next as SuggestionStatus)}
        />
      }
      cards={{ card: suggestionCard, storageKey: 'studio-suggestions' }}
      query={{
        data: suggestions.data,
        isPending: suggestions.isPending,
        isError: suggestions.isError,
        error: suggestions.error,
      }}
      search={{
        label: 'Search suggestions',
        placeholder: 'Search by domain, author or content…',
        value: term,
        onChange: setTerm,
        searchText: (s: AuthoringSuggestion) => [
          s.domain,
          s.id,
          s.created_by ?? '',
          JSON.stringify(s.payload),
        ],
      }}
      body={{
        columns: SUGGESTION_COLUMNS,
        rowKey: (s) => s.id,
        rowClassName: (s) => suggestionRowClassName(s, targetId),
        rowActions: (s) =>
          suggestionRowActions(
            s,
            approve.mutate,
            reject.mutate,
            writing.includes(approveTarget(s.id)),
            writing.includes(rejectTarget(s.id)),
          ),
        messages: {
          loading: 'Loading suggestions…',
          empty: `No ${status} suggestions.`,
          failed: suggestions.error ? 'Failed to load: ' + suggestions.error.message : undefined,
        },
      }}
    />
  )
}

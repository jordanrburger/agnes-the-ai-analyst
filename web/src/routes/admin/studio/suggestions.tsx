import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useAppToast } from '../../../components/Toaster'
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

// Built and tested but not yet flipped (web/spa-routes.json keeps this path
// `spa: false`; the Jinja twin — app/web/templates/admin_studio_suggestions.html
// — still serves production). Legacy strings ported verbatim from
// app/web/static/js/studio_suggestions.js and the template's own copy.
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

function validateSearch(raw: Record<string, unknown>): { suggestion?: string } {
  return typeof raw.suggestion === 'string' && raw.suggestion !== ''
    ? { suggestion: raw.suggestion }
    : {}
}

export const Route = createFileRoute('/admin/studio/suggestions')({
  validateSearch,
  component: StudioSuggestionsRoute,
})

function StudioSuggestionsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => studioSuggestionsApi(api), [api])
  const { suggestion: targetId = '' } = Route.useSearch()
  const queryClient = useQueryClient()
  // The Jinja twin reports through the global `window.appToast`, not a page
  // `.toast-stack` of its own — so this page does too.
  const toast = useAppToast()
  const [status, setStatus] = useState<SuggestionStatus>('pending')
  // One entry per write in flight, so approving one row does not disable
  // another's buttons — React Query's own `isPending` reports only the most
  // recent mutation call (see mcp-sources.tsx for the same reasoning).
  const [writing, setWriting] = useState<readonly string[]>([])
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
  useEffect(() => {
    if (located.data) setStatus(located.data)
  }, [located.data])

  useEffect(() => {
    if (!targetId || !suggestions.data?.some((s) => s.id === targetId)) return
    document
      .querySelector('.index-row--target, .index-card--target')
      ?.scrollIntoView?.({ block: 'center' })
  }, [targetId, suggestions.data])

  useEffect(() => {
    if (suggestions.error) toast('Failed to load: ' + suggestions.error.message, 'error')
  }, [suggestions.error, toast])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_BASE })

  const approve = useMutation({
    onMutate: (s: AuthoringSuggestion) => beginWrite(approveTarget(s.id)),
    onSettled: (_result, _error, s: AuthoringSuggestion) => endWrite(approveTarget(s.id)),
    mutationFn: (s: AuthoringSuggestion) => client.approve(s.id),
    onSuccess: (_result, s: AuthoringSuggestion) => {
      toast(`Approved: ${s.id}`, 'success')
      return invalidate()
    },
    onError: (e: Error) => toast(`Failed: ${e.message}`, 'error'),
  })

  const reject = useMutation({
    onMutate: (s: AuthoringSuggestion) => beginWrite(rejectTarget(s.id)),
    onSettled: (_result, _error, s: AuthoringSuggestion) => endWrite(rejectTarget(s.id)),
    mutationFn: (s: AuthoringSuggestion) => client.reject(s.id),
    onSuccess: (_result, s: AuthoringSuggestion) => {
      toast(`Rejected: ${s.id}`, 'success')
      return invalidate()
    },
    onError: (e: Error) => toast(`Failed: ${e.message}`, 'error'),
  })

  // The legacy runner also resets the toolbar to "pending" once it finishes —
  // that is where a newly-created suggestion lands.
  const runMining = useMutation({
    mutationFn: () => client.runMining(),
    onSuccess: (result) => {
      toast(
        `Mining run: ${result.created.length} candidate(s), ${result.skipped_pii} skipped (PII)`,
        'success',
      )
      setStatus('pending')
      return invalidate()
    },
    onError: (e: Error) => toast(`Mining failed: ${e.message}`, 'error'),
  })

  return (
    <IndexPage
      header={{
        eyebrow: `${bootstrap.instance.brand || 'Agnes'} Studio`,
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
      primaryAction={{
        label: 'Run memory mining',
        // `PrimaryAction` has no disabled affordance (see IndexPage.tsx); the
        // legacy button disables itself for the run's duration
        // (`runBtn.disabled = true` in studio_suggestions.js) — guarded here
        // instead, so a second click while one run is in flight is a no-op
        // rather than a second concurrent mining run.
        onClick: () => {
          if (!runMining.isPending) runMining.mutate()
        },
      }}
      query={{
        data: suggestions.data,
        isPending: suggestions.isPending,
        isError: suggestions.isError,
        error: suggestions.error,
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

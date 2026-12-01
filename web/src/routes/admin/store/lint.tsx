import { createFileRoute } from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../../patterns/toast'
import { IndexPage } from '../../../patterns'
import { storeLintApi } from '../../../features/store-lint/api'
import {
  dismissTarget,
  LINT_ACTIONS_COLUMN,
  LINT_FINDING_COLUMNS,
  lintFindingRowActions,
} from '../../../features/store-lint/columns'
import { LintToolbar } from '../../../features/store-lint/Toolbar'
import type { LintFinding } from '../../../features/store-lint/types'
import { humanError } from '../../../api/errorMessages'
import { termParams, useUrlSearchTerm } from '../../../patterns/listState'
import { useValidatedSearch } from '../../../useValidatedSearch'

const SUBTITLE =
  'Advisory craft findings across published skills. Findings never block publication — they flag bloat, weak triggers, and likely duplicates for authors and curators.'

// Findings-key prefix, shared by both `include_dismissed` variants — a run
// that audits or a dismissal that retires one finding can change what either
// variant returns, so both invalidations below drop the whole prefix rather
// than just the currently-shown variant.
const QUERY_KEY_PREFIX = ['store-lint-findings'] as const
const queryKey = (includeDismissed: boolean) => [...QUERY_KEY_PREFIX, includeDismissed] as const

const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

type LintSearch = { include_dismissed?: true; q?: string }

// Read the way the Jinja handler reads it (app/web/router.py
// `store_lint_admin_page`), so a bookmarked `?include_dismissed=true` opens
// the same view. TanStack's default parser JSON-decodes each value, so the
// flag arrives as a boolean; the string form is accepted too.
function validateSearch(raw: Record<string, unknown>): LintSearch {
  const value = raw.include_dismissed
  return {
    ...(value === true || value === 'true' ? { include_dismissed: true } : {}),
    ...termParams(raw, ['q']),
  }
}

export const Route = createFileRoute('/admin/store/lint')({
  validateSearch,
  component: StoreLintRoute,
})

function StoreLintRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => storeLintApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  // Normalised again here: the root route validates nothing, so its raw
  // search is merged into this route's.
  const includeDismissed = validateSearch(useValidatedSearch(Route)).include_dismissed === true
  // Findings dismissed on this page. The inclusive view refetches a dismissed
  // finding straight back, so its button must not offer the same dismiss
  // again; a completed audit clears the set, since a changed skill can bring
  // a dismissed finding back as an active one.
  const [dismissed, setDismissed] = useState<readonly string[]>([])
  // One entry per dismiss in flight, so a second row's dismiss is not guarded
  // by the first's — React Query's own `isPending` reports only the most
  // recent mutation call, which would disable the wrong row's button.
  const [writing, setWriting] = useState<readonly string[]>([])
  const { term, setTerm } = useUrlSearchTerm()
  const beginWrite = useCallback((target: string) => {
    setWriting((current) => [...current, target])
  }, [])
  const endWrite = useCallback((target: string) => {
    setWriting((current) => without(current, target))
  }, [])

  const findings = useQuery({
    queryKey: queryKey(includeDismissed),
    queryFn: () => client.list(includeDismissed),
  })

  useEffect(() => {
    if (findings.error) toast('Failed to load findings: ' + humanError(findings.error), 'error')
  }, [findings.error])

  const invalidateAll = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY_PREFIX })

  const audit = useMutation({
    mutationFn: () => client.audit(),
    // Returning the refetch keeps the mutation pending until the list shows
    // the audit's results, so the button stays "Auditing…" and disabled
    // until then rather than re-enabling before the new findings arrive.
    onSuccess: (result) => {
      // A 200 can still carry a run that never started: listing the skills
      // failed and nothing was linted, so it is reported as a failure.
      if (result.error) {
        toast('Audit failed: ' + result.error, 'error')
        return
      }
      if (!result.skipped) setDismissed([])
      toast(
        result.skipped
          ? 'Skipped — a recent audit already ran.'
          : `Audited ${result.entities_linted ?? 0} skills, ${result.findings_count ?? 0} findings.`,
        'success',
      )
      return invalidateAll()
    },
    onError: (e: Error) => toast('Audit failed: ' + humanError(e), 'error'),
  })

  const dismiss = useMutation({
    onMutate: (f: LintFinding) => beginWrite(dismissTarget(f)),
    onSettled: (_result, _error, f: LintFinding) => endWrite(dismissTarget(f)),
    mutationFn: (f: LintFinding) => client.dismiss(f.entity_id, f.rule_id),
    onSuccess: (_result, f: LintFinding) => {
      setDismissed((current) => [...current, dismissTarget(f)])
      toast('Dismissed.', 'success')
      return invalidateAll()
    },
    onError: (e: Error) => toast('Dismiss failed: ' + humanError(e), 'error'),
  })

  return (
    <IndexPage
      header={{
        eyebrow: 'Content',
        title: 'Store lint',
        subtitle: SUBTITLE,
        back: { href: '/admin/store/submissions', label: 'Submissions' },
        actions: (
          <LintToolbar
            auditing={audit.isPending}
            onAudit={() => audit.mutate()}
            includeDismissed={includeDismissed}
            onToggleDismissed={() =>
              void navigate({
                resetScroll: false,
                search: (prev) => ({
                  ...prev,
                  include_dismissed: includeDismissed ? undefined : true,
                }),
              })
            }
            lastRun={findings.data?.last_run}
          />
        ),
      }}
      query={{
        data: findings.data?.findings,
        isPending: findings.isPending,
        isError: findings.isError,
        error: findings.error,
      }}
      search={{
        label: 'Search findings',
        placeholder: 'Search by skill, rule or message…',
        value: term,
        onChange: setTerm,
        searchText: (f: LintFinding) => [
          f.entity_name,
          f.entity_id,
          f.rule_id,
          f.message,
          f.severity,
        ],
      }}
      body={{
        columns: LINT_FINDING_COLUMNS,
        rowKey: (f) => f.id,
        rowActions: (f) =>
          lintFindingRowActions(
            f,
            dismiss.mutate,
            writing.includes(dismissTarget(f)),
            dismissed.includes(dismissTarget(f)),
          ),
        pinnedActions: true,
        actionsColumn: LINT_ACTIONS_COLUMN,
        messages: {
          loading: 'Loading findings…',
          empty: 'No advisory findings. Run an audit to check the current store.',
          failed: findings.error ? 'Failed to load: ' + findings.error.message : undefined,
        },
      }}
    ></IndexPage>
  )
}

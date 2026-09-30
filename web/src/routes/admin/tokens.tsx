import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { sectionTabsFor } from '../../bootstrap'
import { ToastStack, useToasts } from '../../components/Toaster'
import { ConfirmAction, IndexPage, SectionTabs } from '../../patterns'
import { adminTokensApi } from '../../features/tokens/api'
import { TOKEN_COLUMNS, tokenCard, tokenRowActions } from '../../features/tokens/columns'
import { TokenFilterBar } from '../../features/tokens/TokenFilterBar'
import { computeStatus } from '../../features/tokens/status'
import { sortTokens } from '../../features/tokens/sort'
import type { AdminToken, TokenSort, TokenStatusFilter } from '../../features/tokens/types'

// Built and tested but not yet flipped (web/spa-routes.json keeps this path
// `spa: false`; the Jinja twin — app/web/templates/admin_tokens.html — still
// serves production). Legacy strings and logic ported verbatim from that
// template's inline script.
//
// Two things the archetype does not (yet) give a cell renderer: a hook onto
// its own `<tr>`/`<article>`, and a way to make `cards` the initial view.
// The legacy page tints the WHOLE revoked/expired card/row (`.is-revoked`,
// `.is-expired` on `.token-card`); `Column`/`IndexCards` have no per-row or
// per-card className passthrough, so only the token name itself strikes
// through here (see `columns.tsx`'s `TokenName`) — reported to the
// orchestrator rather than patched into the shared pattern. Likewise the
// initial view is `'table'`, matching every other page built on this
// archetype (`IndexPage`'s `readView` has no way to default to `'cards'`),
// even though the legacy page is cards-only.
const SUBTITLE =
  'Personal access tokens across all users — for incident response and offboarding. ' +
  'A token carries the issuing user’s own access: whatever they can reach through ' +
  'group membership and resource grants, the token can reach too, until it expires or ' +
  'is revoked. Accounts and group membership are on the People tab.'

const QUERY_KEY = ['admin-tokens'] as const

export const Route = createFileRoute('/admin/tokens')({
  component: AdminTokensRoute,
})

function AdminTokensRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminTokensApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const [status, setStatus] = useState<TokenStatusFilter>('all')
  const [sort, setSort] = useState<TokenSort>({ key: 'created_at', dir: 'desc' })
  const [owner, setOwner] = useState('')
  const [revoking, setRevoking] = useState<AdminToken | null>(null)
  // One entry per write in flight, so revoking one row does not disable
  // another's button (see mcp-sources.tsx for the same reasoning).
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = (id: string) => setWriting((current) => [...current, id])
  const endWrite = (id: string) => setWriting((current) => current.filter((x) => x !== id))

  const tokens = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })

  useEffect(() => {
    if (tokens.error) toast('Failed to load tokens', 'error')
  }, [tokens.error, toast])

  const invalidate = () => queryClient.invalidateQueries({ queryKey: QUERY_KEY })

  const revoke = useMutation({
    onMutate: (t: AdminToken) => beginWrite(t.id),
    onSettled: (_result, _error, t: AdminToken) => endWrite(t.id),
    mutationFn: (t: AdminToken) => client.revoke(t.id),
    onSuccess: (_result, t: AdminToken) => {
      toast('Token revoked', 'success')
      setRevoking((current) => (current?.id === t.id ? null : current))
      return invalidate()
    },
    onError: (e: Error) => toast('Failed: ' + e.message, 'error'),
  })

  const all = tokens.data ?? []
  // Status narrows first (feeding `query.data`, so the six-state machine sees
  // it), then sorts; IndexPage's own `search` narrows owner email on top —
  // the same three-filter AND the legacy `applyFilters`/`sortItems` apply,
  // just split across "what IndexPage owns" and "what this page owns".
  const byStatus =
    status === 'all' ? all : all.filter((t) => computeStatus(t, Date.now()) === status)
  const rows = sortTokens(byStatus, sort)

  const closeConfirm = () => setRevoking(null)
  const revokingThis = revoking !== null && writing.includes(revoking.id)

  return (
    <IndexPage
      header={{
        title: 'People',
        subtitle: SUBTITLE,
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/tokens')} />}
      query={{
        data: rows,
        isPending: tokens.isPending,
        isError: tokens.isError,
        error: tokens.error,
      }}
      search={{
        label: 'Filter by owner email',
        placeholder: 'Search by owner email…',
        value: owner,
        onChange: setOwner,
        matches: (t, term) =>
          (t.user_email || '').toLowerCase().includes(term.trim().toLowerCase()),
      }}
      filter={
        <TokenFilterBar
          tokens={all}
          status={status}
          onStatusChange={setStatus}
          sort={sort}
          onSortChange={setSort}
        />
      }
      cards={{ card: tokenCard, storageKey: 'admin-tokens' }}
      body={{
        columns: TOKEN_COLUMNS,
        rowKey: (t) => t.id,
        rowActions: (t) => tokenRowActions(t, setRevoking, writing.includes(t.id)),
        messages: {
          loading: 'Loading tokens…',
          empty: 'No tokens issued yet.',
          nothingFound: 'No tokens match these filters.',
          failed: tokens.error ? 'Failed to load tokens: ' + tokens.error.message : undefined,
        },
      }}
    >
      <ConfirmAction
        open={revoking !== null}
        title="Revoke this token?"
        body={
          revoking ? (
            <>
              This cannot be undone and will immediately sign out any session using this token.
              <br />
              <strong>{revoking.name}</strong> &middot; {revoking.user_email || revoking.user_id}{' '}
              &middot; <code>{revoking.prefix}&hellip;</code>
            </>
          ) : undefined
        }
        confirmLabel="Revoke token"
        busy={revokingThis}
        onCancel={closeConfirm}
        onConfirm={() => revoking && revoke.mutate(revoking)}
      />
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}

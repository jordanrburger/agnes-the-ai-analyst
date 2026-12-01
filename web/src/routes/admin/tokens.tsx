import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { sectionTabsFor } from '../../bootstrap'
import { toast } from '../../patterns/toast'
import { ConfirmAction, IndexPage, SectionTabs } from '../../patterns'
import { adminTokensApi } from '../../features/tokens/api'
import {
  ownerEmailOf,
  TOKEN_COLUMNS,
  tokenCard,
  tokenRowActions,
} from '../../features/tokens/columns'
import { TokenFilterBar } from '../../features/tokens/TokenFilterBar'
import { computeStatus, rowStatusClass } from '../../features/tokens/status'
import { sortTokens } from '../../features/tokens/sort'
import type { AdminToken, TokenSort, TokenStatusFilter } from '../../features/tokens/types'
import { humanError } from '../../api/errorMessages'
import { termParams, useUrlSearchTerm } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

const SUBTITLE =
  'Personal access tokens across all users — for incident response and offboarding. ' +
  "A token carries the issuing user's own access: whatever they can reach through " +
  'group membership and resource grants, the token can reach too, until it expires or ' +
  'is revoked. Accounts and group membership are on the People tab.'

const QUERY_KEY = ['admin-tokens'] as const

function validateSearch(raw: Record<string, unknown>): { q?: string; user?: string } {
  return termParams(raw, ['q', 'user'])
}

export const Route = createFileRoute('/admin/tokens')({
  validateSearch,
  component: AdminTokensRoute,
})

function AdminTokensRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminTokensApi(api), [api])
  const queryClient = useQueryClient()
  const [status, setStatus] = useState<TokenStatusFilter>('all')
  const [sort, setSort] = useState<TokenSort>({ key: 'created_at', dir: 'desc' })
  const { term: owner, setTerm: setOwner } = useUrlSearchTerm()
  const { user } = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  useEffect(() => {
    if (!user) return
    void navigate({
      search: ({ user: legacy, ...rest }) => ({ ...rest, q: rest.q ?? legacy }),
      replace: true,
      resetScroll: false,
    })
  }, [user, navigate])
  const [revoking, setRevoking] = useState<AdminToken | null>(null)
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = (id: string) => setWriting((current) => [...current, id])
  const endWrite = (id: string) => setWriting((current) => current.filter((x) => x !== id))

  const tokens = useQuery({ queryKey: QUERY_KEY, queryFn: client.list })

  useEffect(() => {
    if (tokens.error) toast('Failed to load tokens', 'error')
  }, [tokens.error])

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
    onError: (e: Error) => toast('Failed: ' + humanError(e), 'error'),
  })

  const all = tokens.data ?? []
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
        label: 'Filter by user email',
        placeholder: 'Search by owner email…',
        value: owner,
        onChange: setOwner,
        searchText: (t) => t.user_email || [ownerEmailOf(t), t.user_id],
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
      cards={{ card: tokenCard, storageKey: 'admin-tokens', defaultView: 'cards' }}
      renderStep={200}
      body={{
        columns: TOKEN_COLUMNS,
        rowKey: (t) => t.id,
        rowActions: (t) => tokenRowActions(t, setRevoking, writing.includes(t.id)),
        rowClassName: (t) => rowStatusClass(computeStatus(t, Date.now())),
        messages: {
          loading: 'Loading tokens…',
          empty: {
            title: 'No tokens issued yet',
            message: 'Personal access tokens appear here once a user issues one.',
          },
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
              <strong>{revoking.name}</strong> &middot; {ownerEmailOf(revoking)} &middot;{' '}
              <code>{revoking.prefix}&hellip;</code>
            </>
          ) : undefined
        }
        confirmLabel="Revoke token"
        busy={revokingThis}
        onCancel={closeConfirm}
        onConfirm={() => revoking && revoke.mutate(revoking)}
      />
    </IndexPage>
  )
}

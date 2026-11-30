import { Button, FormGroup, Label, Select, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useBlocker } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import {
  AppLink,
  ConfirmAction,
  CopyValue,
  DisplayMenu,
  IndexSection,
  Note,
  RowActions,
  StateView,
  type Column,
  type Facet,
  type FacetSelection,
} from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import { computeStatus, parseDate, relTime } from '../tokens/status'
import { profileKeys, type MeProfileApi, type TokenItem } from './api'
import { pluralize } from '../../patterns/pluralize'
import { useUrlSearchTerm } from '../../patterns/listState'

const STATUS_LABEL = {
  active: 'Active',
  expiring: 'Expiring',
  expired: 'Expired',
  revoked: 'Revoked',
} as const

const EXPIRY_ITEMS = [
  { value: '30', label: '30 days' },
  { value: '90', label: '90 days' },
  { value: '365', label: '1 year' },
]

type Ordering = 'newest' | 'oldest' | 'used' | 'unused' | 'expiring' | 'latest'

const ORDERINGS: { value: Ordering; label: string }[] = [
  { value: 'newest', label: 'Newest first' },
  { value: 'oldest', label: 'Oldest first' },
  { value: 'used', label: 'Recently used' },
  { value: 'unused', label: 'Least recently used' },
  { value: 'expiring', label: 'Expiring soonest' },
  { value: 'latest', label: 'Expiring latest' },
]

const time = (value: string | null) => parseDate(value)?.getTime() ?? null

function byTime(pick: (t: TokenItem) => string | null, direction: 1 | -1) {
  return (a: TokenItem, b: TokenItem) => {
    const left = time(pick(a))
    const right = time(pick(b))
    if (left === null) return right === null ? 0 : 1
    if (right === null) return -1
    return (left - right) * direction
  }
}

const COMPARE: Record<Ordering, (a: TokenItem, b: TokenItem) => number> = {
  newest: byTime((t) => t.created_at, -1),
  oldest: byTime((t) => t.created_at, 1),
  used: byTime((t) => t.last_used_at, -1),
  unused: byTime((t) => t.last_used_at, 1),
  expiring: byTime((t) => t.expires_at, 1),
  latest: byTime((t) => t.expires_at, -1),
}

function expiryText(token: TokenItem, now: number): string {
  if (token.revoked_at) return `Revoked ${relTime(token.revoked_at)}`
  if (!token.expires_at) return 'No expiry'
  const expired = computeStatus(token, now) === 'expired'
  return `${expired ? 'Expired' : 'Expires'} ${relTime(token.expires_at)}`
}

export function tokensMeta(tokens: TokenItem[] | undefined): string | undefined {
  if (!tokens) return undefined
  if (tokens.length === 0) return undefined
  const now = Date.now()
  const statuses = tokens.map((t) => computeStatus(t, now))
  const expiring = statuses.filter((s) => s === 'expiring').length
  if (expiring) return `${expiring} expiring`
  const expired = statuses.filter((s) => s === 'expired').length
  if (expired) return `${expired} expired`
  return pluralize(tokens.length, 'token')
}

export function useTokensQuery(api: MeProfileApi) {
  return useQuery({ queryKey: profileKeys.tokens, queryFn: api.tokens })
}

export type TokensQuery = ReturnType<typeof useTokensQuery>

function CreateTokenDialog({
  open,
  api,
  onClose,
  onCreated,
}: {
  open: boolean
  api: MeProfileApi
  onClose: () => void
  onCreated: (token: string) => void
}) {
  const [name, setName] = useState('')
  const [days, setDays] = useState('90')
  const [error, setError] = useState<string | null>(null)
  const create = useMutation({
    mutationFn: () => api.createToken(name.trim(), Number(days)),
    onSuccess: (data) => {
      setName('')
      setDays('90')
      setError(null)
      toast.success('Token created')
      onCreated(data.token)
    },
    onError: (e) => setError(e instanceof Error && e.message ? e.message : 'Create failed.'),
  })
  const submit = () => {
    if (!name.trim()) {
      setError('Token name is required')
      return
    }
    create.mutate()
  }
  return (
    <DialogShell
      open={open}
      title="Create a personal access token"
      body="Long-lived tokens let the CLI, CI jobs, and Claude Code talk to the server without a browser session. You'll see the token value exactly once."
      initialFocusId="token-name"
      onDismiss={onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={create.isPending}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} disabled={create.isPending}>
            {create.isPending ? 'Creating…' : 'Create token'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="token-name">Token name</Label>
        <TextInput
          id="token-name"
          maxLength={64}
          placeholder="e.g. laptop, github-ci"
          value={name}
          onValueChange={(value) => setName(String(value))}
        />
      </FormGroup>
      <FormGroup>
        <Label>Expires in</Label>
        <Select
          aria-label="Expires in"
          items={EXPIRY_ITEMS}
          value={days}
          onValueChange={(value) => setDays(String(value))}
        />
      </FormGroup>
      {error ? <Note tone="warn">{error}</Note> : null}
    </DialogShell>
  )
}

function RevealPanel({ token, onHide }: { token: string; onHide: () => void }) {
  const blocker = useBlocker({
    shouldBlockFn: () => true,
    enableBeforeUnload: () => true,
    withResolver: true,
  })
  const blocked = blocker.status === 'blocked'
  return (
    <Note tone="warn">
      <ConfirmAction
        open={blocked}
        title="Leave without copying your token?"
        body="The token is shown only once. After you leave it cannot be displayed again."
        confirmLabel="Leave"
        busy={false}
        tone="danger"
        onCancel={() => blocked && blocker.reset()}
        onConfirm={() => blocked && blocker.proceed()}
      />
      <p>
        <strong>Copy your token now — it will not be shown again.</strong> This is the only time the
        full token is visible. Store it securely (a password manager or CI secret store).
      </p>
      <CopyValue label="Personal access token" value={token} secret />
      <p>
        Sign in with the <code>agnes</code> CLI by running this command and pasting the token when
        it asks:
      </p>
      <CopyValue
        label="CLI command"
        value={`agnes auth import-token --server ${window.location.origin}`}
      />
      <Button variant="secondary" onClick={onHide}>
        Hide
      </Button>
    </Note>
  )
}

const statusFacet: Facet<TokenItem> = {
  key: 'status',
  label: 'Status',
  order: Object.values(STATUS_LABEL),
  values: (t) => [STATUS_LABEL[computeStatus(t, Date.now())]],
}

export function TokensActions({ onCreate }: { onCreate: () => void }) {
  return (
    <Button variant="primary" onClick={onCreate}>
      New token
    </Button>
  )
}

export function TokensBody({
  api,
  brand,
  query,
  creating,
  onCreateClose,
}: {
  api: MeProfileApi
  brand: string
  query: TokensQuery
  creating: boolean
  onCreateClose: () => void
}) {
  const queryClient = useQueryClient()
  const [revealed, setRevealed] = useState<string | null>(null)
  const { term, setTerm } = useUrlSearchTerm()
  const [selection, setSelection] = useState<FacetSelection>({})
  const [ordering, setOrdering] = useState<Ordering>('newest')
  const [pending, setPending] = useState<TokenItem | null>(null)
  const refresh = () => queryClient.invalidateQueries({ queryKey: profileKeys.tokens })
  const revoke = useMutation({
    mutationFn: (id: string) => api.revokeToken(id),
    onSuccess: async () => {
      setPending(null)
      toast.success('Token revoked')
      await refresh()
    },
    onError: () => toast.error('Revoking the token failed.'),
  })
  const sorted = useMemo(
    () => (query.data ? [...query.data].sort(COMPARE[ordering]) : undefined),
    [query.data, ordering],
  )
  const now = Date.now()
  const columns: Column<TokenItem>[] = [
    {
      id: 'name',
      header: 'Name',
      cell: (t) => (
        <span>
          <strong>{t.name}</strong> <code>{t.prefix}…</code>
        </span>
      ),
    },
    { id: 'status', header: 'Status', cell: (t) => STATUS_LABEL[computeStatus(t, now)] },
    { id: 'expiry', header: 'Expiry', cell: (t) => expiryText(t, now) },
    {
      id: 'used',
      header: 'Usage',
      cell: (t) => (t.last_used_at ? `Last used ${relTime(t.last_used_at)}` : 'Never used'),
    },
    {
      id: 'actions',
      header: '',
      cell: (t) =>
        t.revoked_at ? null : (
          <RowActions
            actions={[{ label: 'Revoke', tone: 'danger', onClick: () => setPending(t) }]}
          />
        ),
    },
  ]
  return (
    <div>
      <p>
        How much you use {brand} is on <AppLink href="/me/activity">Your activity</AppLink>.
      </p>
      {revealed ? <RevealPanel token={revealed} onHide={() => setRevealed(null)} /> : null}
      <IndexSection
        title="Tokens"
        headless
        query={{
          data: sorted,
          isPending: query.isPending,
          isError: query.isError,
          error: query.error,
        }}
        toolbarLabel="Search and filter tokens"
        search={{
          label: 'Search tokens',
          placeholder: 'Search tokens…',
          value: term,
          onChange: setTerm,
          searchText: (t) => [t.name, t.prefix],
        }}
        facets={{
          label: 'Filter tokens',
          list: [statusFacet],
          selection,
          onChange: setSelection,
        }}
        toolbarExtra={
          <DisplayMenu
            ordering={{
              items: ORDERINGS,
              value: ordering,
              onChange: (value) => setOrdering(value as Ordering),
            }}
          />
        }
        count={{ noun: 'token' }}
        empty={
          <StateView
            state="empty"
            message="No tokens yet — create one to use the API or the agnes CLI."
          />
        }
        nothingFound="No tokens match these filters."
        body={{
          columns,
          rowKey: (t) => t.id,
          messages: { loading: 'Loading tokens…', empty: '' },
        }}
      />
      <CreateTokenDialog
        open={creating}
        api={api}
        onClose={onCreateClose}
        onCreated={async (token) => {
          setRevealed(token)
          onCreateClose()
          await refresh()
        }}
      />
      <ConfirmAction
        open={pending !== null}
        title="Revoke this token?"
        body="This cannot be undone and will immediately sign out any session using this token."
        confirmLabel="Revoke token"
        busyLabel="Revoking…"
        busy={revoke.isPending}
        tone="danger"
        onCancel={() => setPending(null)}
        onConfirm={() => pending && revoke.mutate(pending.id)}
      />
    </div>
  )
}

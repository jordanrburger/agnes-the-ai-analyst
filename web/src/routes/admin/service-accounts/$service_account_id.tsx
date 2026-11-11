import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { ConfirmAction, DetailPage, StateView } from '../../../patterns'
import { pluralize } from '../../../patterns/pluralize'
import { toast } from '../../../patterns/toast'
import { HeaderAction } from '../../../features/admin-user-detail/HeaderAction'
import { adminUsersApi } from '../../../features/admin-users/api'
import { refusalText } from '../../../features/admin-users/refusals'
import type { CreatedToken, TokenKind } from '../../../features/admin-users/types'
import { serviceAccountApi } from '../../../features/admin-service-account/api'
import { EditDialog, MintTokenDialog } from '../../../features/admin-service-account/dialogs'
import {
  AccountNotes,
  accountName,
  accountSections,
  activeTokens,
  headerFacts,
} from '../../../features/admin-service-account/sections'
import type {
  AccountChange,
  AccountToken,
  MintRequest,
  ServiceAccountDetail,
} from '../../../features/admin-service-account/types'

export const Route = createFileRoute('/admin/service-accounts/$service_account_id')({
  remountDeps: ({ params }) => params.service_account_id,
  component: ServiceAccountRoute,
})

type Confirm = { kind: 'deactivate' } | { kind: 'revoke'; token: AccountToken }

function deactivateText(account: ServiceAccountDetail, now: number): string {
  const tokens = activeTokens(account, now)
  const stop =
    tokens > 0
      ? `Its ${pluralize(tokens, 'active token stops', 'active tokens stop')} working at once.`
      : 'Every token it holds stops working at once.'
  return `${stop} Its groups and tokens stay, so you can activate it again.`
}

function ServiceAccountRoute() {
  const { service_account_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => serviceAccountApi(api), [api])
  const users = useMemo(() => adminUsersApi(api), [api])
  const queryClient = useQueryClient()
  const brand = bootstrap.instance.name
  const now = Date.now()

  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const [editing, setEditing] = useState(false)
  const [editError, setEditError] = useState<string | null>(null)
  const [minting, setMinting] = useState(false)
  const [mintError, setMintError] = useState<string | null>(null)
  const [minted, setMinted] = useState<{ token: CreatedToken; kind: TokenKind } | null>(null)

  const key = ['admin-service-account', service_account_id] as const
  const query = useQuery({ queryKey: key, queryFn: () => client.get(service_account_id) })
  const groups = useQuery({ queryKey: ['admin-users', 'groups'], queryFn: users.groups })

  useEffect(() => {
    if (query.data) document.title = `${accountName(query.data)} — Service account — ${brand}`
  }, [query.data, brand])

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: key }),
      queryClient.invalidateQueries({ queryKey: ['admin-users', 'service-accounts'] }),
    ])
  const failed = (e: Error) => toast('Failed: ' + refusalText(e), 'error')

  const setActive = useMutation({
    mutationFn: (active: boolean) => client.update(service_account_id, { active }),
    onSuccess: (_r, active) => {
      toast(active ? 'Service account activated' : 'Service account deactivated', 'success')
      setConfirm(null)
      return refresh()
    },
    onError: (e: Error) => {
      setConfirm(null)
      failed(e)
    },
  })

  const save = useMutation({
    mutationFn: (change: AccountChange) => client.update(service_account_id, change),
    onMutate: () => setEditError(null),
    onSuccess: () => {
      toast('Service account saved', 'success')
      setEditing(false)
      return refresh()
    },
    onError: (e: Error) => setEditError(refusalText(e)),
  })

  const mint = useMutation({
    mutationFn: (request: MintRequest) => client.mintToken(service_account_id, request),
    onMutate: () => setMintError(null),
    onSuccess: (token, request) => {
      setMinted({ token, kind: request.kind })
      return refresh()
    },
    onError: (e: Error) => setMintError(refusalText(e)),
    meta: { success: { inPlace: true } },
  })

  const revoke = useMutation({
    mutationFn: (token: AccountToken) => client.revokeToken(token.id),
    onSuccess: () => {
      toast('Token revoked', 'success')
      setConfirm(null)
      return refresh()
    },
    onError: (e: Error) => {
      setConfirm(null)
      failed(e)
    },
  })

  const openMint = () => {
    setMintError(null)
    setMinted(null)
    setMinting(true)
  }
  const closeMint = () => {
    if (mint.isPending) return
    setMinting(false)
    setMinted(null)
    setMintError(null)
  }

  const name = query.data ? accountName(query.data) : service_account_id

  return (
    <DetailPage
      wide
      query={query}
      header={(account) => ({
        eyebrow: 'Service account',
        title: accountName(account),
        subtitle: account.purpose || undefined,
        back: { href: '/admin/users', label: 'People' },
        status: account.active ? undefined : { label: 'Deactivated', tone: 'stopped' },
        facts: headerFacts(account, now),
        secondaryAction: (
          <HeaderAction
            label="Edit"
            busyLabel="Saving…"
            busy={save.isPending}
            onClick={() => {
              setEditError(null)
              setEditing(true)
            }}
          />
        ),
        menu: account.active
          ? [
              {
                label: 'Deactivate',
                danger: true,
                onSelect: () => setConfirm({ kind: 'deactivate' }),
              },
            ]
          : undefined,
        menuLabel: `More actions for ${accountName(account)}`,
      })}
      notes={(account) => (
        <AccountNotes
          account={account}
          now={now}
          activating={setActive.isPending}
          onActivate={() => {
            if (!setActive.isPending) setActive.mutate(true)
          }}
        />
      )}
      sections={(account) =>
        accountSections({
          account,
          now,
          busy: revoke.isPending,
          onMint: openMint,
          onRevoke: (token) => setConfirm({ kind: 'revoke', token }),
        })
      }
      loading="Loading service account…"
      notFound={<StateView state="not_found" message="This service account no longer exists." />}
    >
      {query.data && (
        <EditDialog
          account={query.data}
          open={editing}
          jobsEnabled={bootstrap.flags?.guards.data_app_jobs === true}
          groups={groups}
          busy={save.isPending}
          error={editError}
          onCancel={() => setEditing(false)}
          onSubmit={(change) => save.mutate(change)}
        />
      )}
      <MintTokenDialog
        account={minting ? (query.data ?? null) : null}
        busy={mint.isPending}
        error={mintError}
        minted={minted}
        accountsV2
        onCancel={closeMint}
        onSubmit={(request) => mint.mutate(request)}
      />
      <ConfirmAction
        open={confirm !== null}
        title={
          confirm?.kind === 'deactivate'
            ? `Deactivate ${name}?`
            : confirm?.kind === 'revoke'
              ? `Revoke ${confirm.token.name}?`
              : ''
        }
        body={
          confirm?.kind === 'deactivate' && query.data
            ? deactivateText(query.data, now)
            : confirm?.kind === 'revoke'
              ? 'Anything signing in with this token stops working right away.'
              : ''
        }
        confirmLabel={confirm?.kind === 'deactivate' ? 'Deactivate' : 'Revoke'}
        busyLabel="Working…"
        busy={setActive.isPending || revoke.isPending}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (confirm?.kind === 'deactivate') setActive.mutate(false)
          else if (confirm?.kind === 'revoke') revoke.mutate(confirm.token)
        }}
      />
    </DetailPage>
  )
}

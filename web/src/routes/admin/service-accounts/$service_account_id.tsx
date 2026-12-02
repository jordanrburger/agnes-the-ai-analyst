import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { ConfirmAction, DetailPage, StateView } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import { HeaderAction } from '../../../features/admin-user-detail/HeaderAction'
import { adminUsersApi } from '../../../features/admin-users/api'
import { refusalText } from '../../../features/admin-users/refusals'
import type { CreatedToken, TokenKind } from '../../../features/admin-users/types'
import { serviceAccountApi } from '../../../features/admin-service-account/api'
import { usePolicyTables } from '../../../features/admin-service-account/policyTables'
import {
  DeactivateAccountDialog,
  EditDialog,
  MintTokenDialog,
  useDirectorySourceChoice,
  useSiteRegistrarChoice,
} from '../../../features/admin-service-account/dialogs'
import {
  AccountNotes,
  accountName,
  accountSections,
  headerFacts,
} from '../../../features/admin-service-account/sections'
import type {
  AccountChange,
  AccountToken,
  MintRequest,
} from '../../../features/admin-service-account/types'

export const Route = createFileRoute('/admin/service-accounts/$service_account_id')({
  remountDeps: ({ params }) => params.service_account_id,
  component: ServiceAccountRoute,
})

type Confirm = { kind: 'deactivate' } | { kind: 'revoke'; token: AccountToken }

function ServiceAccountRoute() {
  const { service_account_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => serviceAccountApi(api), [api])
  const users = useMemo(() => adminUsersApi(api), [api])
  const queryClient = useQueryClient()
  const brand = bootstrap.instance.name
  const now = Date.now()
  const showApps = bootstrap.switches?.data_app_service_identity === true
  const showPolicyTables = bootstrap.switches?.synced_row_rules === true
  const siteRegistrationOn = bootstrap.switches?.sharepoint_site_registration === true

  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const [editing, setEditing] = useState(false)
  const [editError, setEditError] = useState<string | null>(null)
  const [minting, setMinting] = useState(false)
  const [mintError, setMintError] = useState<string | null>(null)
  const [minted, setMinted] = useState<{ token: CreatedToken; kind: TokenKind } | null>(null)
  const siteRegistration = useSiteRegistrarChoice(
    client.siteRegistrarConnections,
    minting ? service_account_id : null,
    siteRegistrationOn,
  )
  const directorySources = useDirectorySourceChoice(client.directorySources, minting, true)

  const key = ['admin-service-account', service_account_id] as const
  const query = useQuery({ queryKey: key, queryFn: () => client.get(service_account_id) })
  const groups = useQuery({ queryKey: ['admin-users', 'groups'], queryFn: users.groups })
  const policyTables = usePolicyTables({
    api,
    serviceAccountId: service_account_id,
    account: query.data,
    enabled: showPolicyTables,
    jobsEnabled: bootstrap.flags?.guards.data_app_jobs === true,
    onEditJobRights: () => {
      setEditError(null)
      setEditing(true)
    },
  })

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
      sections={(account) => [
        ...accountSections({
          account,
          now,
          busy: revoke.isPending,
          showApps,
          onMint: openMint,
          onRevoke: (token) => setConfirm({ kind: 'revoke', token }),
        }),
        ...(showPolicyTables ? [policyTables.section] : []),
      ]}
      loading="Loading service account…"
      notFound={<StateView state="not_found" message="This service account no longer exists." />}
    >
      {showPolicyTables && policyTables.dialogs}
      {query.data && (
        <EditDialog
          account={query.data}
          open={editing}
          jobsEnabled={bootstrap.flags?.guards.data_app_jobs === true}
          policyWritesEnabled={showPolicyTables}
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
        siteRegistration={siteRegistration}
        directorySources={directorySources}
        onCancel={closeMint}
        onSubmit={(request) => mint.mutate(request)}
      />
      <DeactivateAccountDialog
        account={confirm?.kind === 'deactivate' ? (query.data ?? null) : null}
        detail={query.data}
        loadApps={client.boundApps}
        busy={setActive.isPending}
        onCancel={() => setConfirm(null)}
        onConfirm={() => setActive.mutate(false)}
      />
      <ConfirmAction
        open={confirm?.kind === 'revoke'}
        title={confirm?.kind === 'revoke' ? `Revoke ${confirm.token.name}?` : ''}
        body="Anything signing in with this token stops working right away."
        confirmLabel="Revoke"
        busyLabel="Working…"
        busy={revoke.isPending}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (confirm?.kind === 'revoke') revoke.mutate(confirm.token)
        }}
      />
    </DetailPage>
  )
}

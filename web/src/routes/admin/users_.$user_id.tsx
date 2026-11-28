import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { toast } from '../../patterns/toast'
import {
  ConfirmAction,
  DetailPage,
  formatUsd,
  type DetailSection,
  type OverflowMenuItem,
} from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { adminUsersApi } from '../../features/admin-users/api'
import { LinkDialog } from '../../features/admin-users/dialogs'
import { refusalText, syncGroupsRefusal } from '../../features/admin-users/refusals'
import { useConfirmOwned } from '../../features/admin-access/ownedGroups'
import type { AdminUser, LinkResult } from '../../features/admin-users/types'
import { adminUserDetailApi } from '../../features/admin-user-detail/api'
import { HeaderAction } from '../../features/admin-user-detail/HeaderAction'
import { RenameDialog } from '../../features/admin-user-detail/RenameDialog'
import { TopupDialog } from '../../features/admin-user-detail/TopupDialog'
import {
  UserNotes,
  displayName,
  headerFacts,
  userSections,
} from '../../features/admin-user-detail/sections'
import type { Membership, UserToken } from '../../features/admin-user-detail/types'
import { LibraryPreviewBody, libraryPreviewMeta } from '../../features/admin-user-detail/library'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { serviceAccountApi } from '../../features/admin-service-account/api'
import { BoundAppsWarning, useBoundApps } from '../../features/admin-service-account/dialogs'

export const Route = createFileRoute('/admin/users_/$user_id')({
  remountDeps: ({ params }) => params.user_id,
  component: AdminUserDetailRoute,
})

type Confirm =
  | { kind: 'deactivate' }
  | { kind: 'delete' }
  | { kind: 'reset' }
  | { kind: 'remove-group'; membership: Membership }
  | { kind: 'revoke'; token: UserToken }
  | { kind: 'clear-topup'; day: string | undefined }

function AdminUserDetailRoute() {
  const { user_id } = Route.useParams()
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminUserDetailApi(api), [api])
  const users = useMemo(() => adminUsersApi(api), [api])
  const queryClient = useQueryClient()
  const brand = bootstrap.instance.name
  const now = Date.now()

  const [confirm, setConfirm] = useState<Confirm | null>(null)
  const accounts = useMemo(() => serviceAccountApi(api), [api])
  const endsAccount = confirm?.kind === 'deactivate' || confirm?.kind === 'delete'
  const boundApps = useBoundApps(accounts.boundApps, endsAccount ? user_id : null)
  const [renaming, setRenaming] = useState(false)
  const [toppingUp, setToppingUp] = useState(false)
  const [topupDay, setTopupDay] = useState<string | undefined>(undefined)
  const [link, setLink] = useState<LinkResult | null>(null)
  const [sessionsOffset, setSessionsOffset] = useState(0)
  const [activityOffset, setActivityOffset] = useState(0)

  const key = ['admin-user', user_id] as const
  const query = useQuery({ queryKey: key, queryFn: () => client.get(user_id) })
  const memberships = useQuery({
    queryKey: [...key, 'memberships'],
    queryFn: () => client.memberships(user_id),
  })
  const groups = useQuery({ queryKey: ['admin-groups'], queryFn: () => users.groups() })
  const shares = useQuery({ queryKey: [...key, 'shares'], queryFn: () => client.shares(user_id) })
  const access = useQuery({
    queryKey: [...key, 'effective-access'],
    queryFn: () => client.effectiveAccess(user_id),
  })
  const preview = useQuery({
    queryKey: [...key, 'library-preview'],
    queryFn: () => client.libraryPreview(user_id),
  })
  const packages = useQuery({ queryKey: ['admin-access-packages'], queryFn: client.allPackages })
  const tokens = useQuery({ queryKey: [...key, 'tokens'], queryFn: () => client.tokens(user_id) })
  const budget = useQuery({
    queryKey: [...key, 'daily-budget'],
    queryFn: () => client.dailyBudget(user_id),
  })
  const sessions = useQuery({
    queryKey: [...key, 'sessions', sessionsOffset],
    queryFn: () => client.sessions(user_id, sessionsOffset),
  })
  const activity = useQuery({
    queryKey: [...key, 'activity', activityOffset],
    queryFn: () => client.activity(user_id, activityOffset),
  })

  useEffect(() => {
    if (query.data) document.title = `${displayName(query.data)} — Person — ${brand}`
  }, [query.data, brand])

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: key }),
      queryClient.invalidateQueries({ queryKey: ['admin-users'] }),
    ])
  const isSelf = bootstrap.user.id === user_id
  const failed = (e: Error) => toast('Failed: ' + refusalText(e), 'error')

  const setActive = useMutation({
    mutationFn: (active: boolean) => users.setActive(user_id, active),
    onSuccess: (_, active) => {
      toast(active ? 'Account reactivated' : 'Account deactivated', 'success')
      setConfirm(null)
      return refresh()
    },
    onError: failed,
  })

  const resetPassword = useMutation({
    mutationFn: () => users.resetPassword(user_id),
    onSuccess: (result) => {
      setConfirm(null)
      if (!query.data) return
      if (!result.reset_url) {
        toast(
          result.email_sent
            ? `Reset link emailed to ${query.data.email}`
            : `The reset link could not be emailed to ${query.data.email}`,
          result.email_sent ? 'success' : 'error',
        )
        return
      }
      setLink({
        title: 'Password reset link',
        email: query.data.email,
        url: result.reset_url,
        emailSent: result.email_sent,
        kind: 'reset',
      })
    },
    onError: (e: Error) => {
      setConfirm(null)
      failed(e)
    },
  })

  const [syncGroupsMessage, setSyncGroupsMessage] = useState<string | null>(null)
  const remove = useMutation({
    mutationFn: (withSyncGroups: boolean) => users.remove(user_id, withSyncGroups),
    onSuccess: () => {
      toast('Person deleted', 'success')
      setConfirm(null)
      setSyncGroupsMessage(null)
      void queryClient.invalidateQueries({ queryKey: ['admin-users'] })
      return navigate({ to: '/admin/users' })
    },
    onError: (e: Error, withSyncGroups) => {
      setConfirm(null)
      setSyncGroupsMessage(null)
      const syncGroups = withSyncGroups ? null : syncGroupsRefusal(e)
      if (syncGroups) setSyncGroupsMessage(syncGroups)
      else failed(e)
    },
  })

  const rename = useMutation({
    mutationFn: (name: string) => client.rename(user_id, name),
    onSuccess: () => {
      toast('Name saved', 'success')
      setRenaming(false)
      return refresh()
    },
    onError: failed,
  })

  const confirmOwned = useConfirmOwned()
  const addGroup = useMutation({
    mutationFn: (groupId: string) =>
      confirmOwned.confirmable((confirm) => client.addMembership(user_id, groupId, confirm)),
    onSuccess: (done) => {
      if (!done) return
      toast('Added to group', 'success')
      return refresh()
    },
    onError: failed,
  })

  const removeGroup = useMutation({
    mutationFn: (membership: Membership) =>
      confirmOwned.confirmable((confirm) =>
        client.removeMembership(user_id, membership.group_id, confirm),
      ),
    onSuccess: (done) => {
      setConfirm(null)
      if (!done) return
      toast('Removed from group', 'success')
      return refresh()
    },
    onError: failed,
  })

  const revoke = useMutation({
    mutationFn: (token: UserToken) => client.revokeToken(token.id),
    onSuccess: () => {
      toast('Token revoked', 'success')
      setConfirm(null)
      return refresh()
    },
    onError: failed,
  })

  const setTopup = useMutation({
    mutationFn: ({ amount, reason }: { amount: number; reason: string | null }) =>
      client.setTopup(user_id, topupDay, amount, reason),
    onSuccess: (next) => {
      toast(`${name} has ${formatUsd(next.effective_cap_usd)} for today`, 'success')
      setToppingUp(false)
      queryClient.setQueryData([...key, 'daily-budget'], next)
    },
    onError: (e: Error) => {
      if (dayChanged(e)) {
        setToppingUp(false)
        failed(e)
      }
      return queryClient.invalidateQueries({ queryKey: [...key, 'daily-budget'] })
    },
  })

  const clearTopup = useMutation({
    mutationFn: (day: string | undefined) => client.clearTopup(user_id, day),
    onSuccess: () => {
      toast(
        `Extra budget removed; ${name} has ${formatUsd(budget.data?.daily_cap_usd ?? 0)} for today`,
        'success',
      )
      setConfirm(null)
      return queryClient.invalidateQueries({ queryKey: [...key, 'daily-budget'] })
    },
    onError: (e: Error) => {
      setConfirm(null)
      failed(e)
      return queryClient.invalidateQueries({ queryKey: [...key, 'daily-budget'] })
    },
  })

  const confirmBusy =
    setActive.isPending ||
    remove.isPending ||
    resetPassword.isPending ||
    removeGroup.isPending ||
    revoke.isPending ||
    clearTopup.isPending

  const viewAs = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () => client.viewAs(user_id, `/admin/users/${encodeURIComponent(user_id)}#library`),
    onSuccess: ({ redirect }) => {
      try {
        new BroadcastChannel('agnes-identity').postMessage({ type: 'changed' })
      } catch {
        void 0
      }
      window.location.assign(redirect)
    },
    onError: (e: Error) => toast(`Could not open a page as them: ${humanError(e)}`, 'error'),
  })

  const menuFor = (user: AdminUser): OverflowMenuItem[] => [
    ...(user.active && !isSelf
      ? [
          {
            label: viewAs.isPending ? 'Opening…' : 'View a page as them',
            onSelect: () => viewAs.mutate(),
          },
        ]
      : []),
    { label: 'Rename', onSelect: () => setRenaming(true) },
    ...(user.active && !isSelf
      ? [{ label: 'Deactivate', danger: true, onSelect: () => setConfirm({ kind: 'deactivate' }) }]
      : []),
    ...(user.is_sso_user || isSelf
      ? []
      : [{ label: 'Delete person', danger: true, onSelect: () => setConfirm({ kind: 'delete' }) }]),
  ]

  const secondaryFor = (user: AdminUser) => {
    if (!user.active && isSelf) return undefined
    if (!user.active)
      return (
        <HeaderAction
          label="Reactivate"
          busyLabel="Reactivating…"
          busy={setActive.isPending}
          onClick={() => setActive.mutate(true)}
        />
      )
    if (user.is_sso_user) return undefined
    return (
      <HeaderAction
        label="Reset password"
        busyLabel="Creating link…"
        busy={resetPassword.isPending}
        onClick={() => setConfirm({ kind: 'reset' })}
      />
    )
  }

  const name = query.data ? displayName(query.data) : user_id

  return (
    <DetailPage
      wide
      query={query}
      header={(user) => ({
        eyebrow: 'People',
        title: displayName(user),
        subtitle: user.name ? user.email : undefined,
        back: { href: '/admin/users', label: 'People' },
        media: { name: displayName(user), seed: user.email, shape: 'avatar' },
        status: user.active
          ? { label: 'Active', tone: 'ready' }
          : { label: 'Deactivated', tone: 'stopped' },
        facts: headerFacts(user, now),
        secondaryAction: secondaryFor(user),
        menu: menuFor(user),
        menuLabel: `More actions for ${displayName(user)}`,
      })}
      notes={(user) => <UserNotes user={user} brand={brand} />}
      sections={(user) =>
        withLibrary(
          userSections({
            user,
            brand,
            groups: {
              memberships,
              groups,
              busy: addGroup.isPending || removeGroup.isPending,
              onAdd: (groupId) => addGroup.mutate(groupId),
              onRemove: (membership) => setConfirm({ kind: 'remove-group', membership }),
            },
            shares,
            access,
            tokens: {
              tokens,
              now,
              busy: revoke.isPending,
              onRevoke: (token) => setConfirm({ kind: 'revoke', token }),
            },
            budget: {
              budget,
              busy: setTopup.isPending || clearTopup.isPending,
              onRetry: () => void budget.refetch(),
              onEdit: () => {
                setTopup.reset()
                setTopupDay(budget.data?.day)
                setToppingUp(true)
              },
            },
            sessions: { page: sessions, offset: sessionsOffset, onOffset: setSessionsOffset },
            activity: { page: activity, offset: activityOffset, onOffset: setActivityOffset },
          }),
          {
            id: 'library',
            title: 'What their Library shows',
            meta: libraryPreviewMeta(preview.data),
            collapsible: 'closed',
            body: (
              <LibraryPreviewBody
                userId={user_id}
                preview={preview}
                access={access}
                packages={packages}
              />
            ),
          },
        )
      }
      loading="Loading person…"
      failed={<StateView state="failed" message="Failed to load this person." />}
      notFound={<StateView state="not_found" message="This person no longer exists." />}
    >
      {query.data && (
        <RenameDialog
          user={query.data}
          open={renaming}
          busy={rename.isPending}
          onCancel={() => setRenaming(false)}
          onSubmit={(value) => rename.mutate(value)}
        />
      )}
      <TopupDialog
        name={name}
        budget={budget.data}
        open={toppingUp}
        busy={setTopup.isPending}
        error={setTopup.error ? refusalText(setTopup.error) : undefined}
        onCancel={() => setToppingUp(false)}
        onRemove={() => {
          setToppingUp(false)
          setConfirm({ kind: 'clear-topup', day: topupDay })
        }}
        onSubmit={(amount, reason) => setTopup.mutate({ amount, reason })}
      />
      {confirmOwned.dialog}
      <LinkDialog result={link} onClose={() => setLink(null)} />
      <ConfirmAction
        open={confirm !== null}
        title={
          confirm?.kind === 'deactivate'
            ? `Deactivate ${name}?`
            : confirm?.kind === 'delete'
              ? `Delete ${name}?`
              : confirm?.kind === 'reset'
                ? `Reset password for ${name}?`
                : confirm?.kind === 'remove-group'
                  ? `Remove from ${confirm.membership.group_display_name || confirm.membership.group_name}?`
                  : confirm?.kind === 'revoke'
                    ? `Revoke ${confirm.token.name}?`
                    : confirm?.kind === 'clear-topup'
                      ? `Remove today's extra budget for ${name}?`
                      : ''
        }
        body={
          confirm?.kind === 'deactivate'
            ? 'They will not be able to sign in until reactivated. Groups and tokens stay as they are.'
            : confirm?.kind === 'delete'
              ? 'The account is removed for good, together with its group memberships. This cannot be undone.'
              : confirm?.kind === 'reset'
                ? 'A one-time link to set a new password is created and, when email is set up, sent to them.'
                : confirm?.kind === 'remove-group'
                  ? `${name} loses everything that ${confirm.membership.group_display_name || confirm.membership.group_name} grants.`
                  : confirm?.kind === 'revoke'
                    ? 'Anything signing in with this token stops working right away.'
                    : confirm?.kind === 'clear-topup'
                      ? `Their budget for the rest of today goes back to ${formatUsd(budget.data?.daily_cap_usd ?? 0)}. If they have spent more, their next message is refused.`
                      : ''
        }
        confirmLabel={
          confirm?.kind === 'deactivate'
            ? 'Deactivate'
            : confirm?.kind === 'delete'
              ? 'Delete person'
              : confirm?.kind === 'reset'
                ? 'Create reset link'
                : confirm?.kind === 'remove-group'
                  ? 'Remove'
                  : confirm?.kind === 'clear-topup'
                    ? 'Remove extra budget'
                    : 'Revoke'
        }
        busyLabel="Working…"
        busy={confirmBusy}
        confirmDisabled={boundApps.blocked}
        tone={confirm?.kind === 'reset' ? 'primary' : 'danger'}
        onCancel={() => setConfirm(null)}
        onConfirm={() => {
          if (confirm?.kind === 'deactivate') setActive.mutate(false)
          else if (confirm?.kind === 'delete') remove.mutate(false)
          else if (confirm?.kind === 'reset') resetPassword.mutate()
          else if (confirm?.kind === 'remove-group') removeGroup.mutate(confirm.membership)
          else if (confirm?.kind === 'revoke') revoke.mutate(confirm.token)
          else if (confirm?.kind === 'clear-topup') clearTopup.mutate(confirm.day)
        }}
      >
        {endsAccount && (
          <BoundAppsWarning
            bound={boundApps}
            action={confirm?.kind === 'delete' ? 'Deleting' : 'Deactivating'}
          />
        )}
      </ConfirmAction>
      <ConfirmAction
        open={syncGroupsMessage !== null}
        title="Delete its owned groups too?"
        body={syncGroupsMessage ?? undefined}
        confirmLabel="Delete account and groups"
        tone="danger"
        busy={remove.isPending}
        onCancel={() => setSyncGroupsMessage(null)}
        onConfirm={() => remove.mutate(true)}
      />
    </DetailPage>
  )
}

function dayChanged(error: Error): boolean {
  if (!(error instanceof ApiError) || error.status !== 409) return false
  const detail = error.detail as { code?: unknown } | undefined
  return error.code === 'day_changed' || detail?.code === 'day_changed'
}

function withLibrary(sections: DetailSection[], library: DetailSection): DetailSection[] {
  const at = sections.findIndex((section) => section.id === 'effective-access')
  return at < 0
    ? [...sections, library]
    : [...sections.slice(0, at + 1), library, ...sections.slice(at + 1)]
}

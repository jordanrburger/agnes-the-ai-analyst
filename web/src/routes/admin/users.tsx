import { AppLink } from '../../patterns/AppLink'
import {
  keepPreviousData,
  useMutation,
  useQueries,
  useQuery,
  useQueryClient,
} from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { sectionTabsFor } from '../../bootstrap'
import { toast } from '../../patterns/toast'
import {
  ConfirmAction,
  IndexPage,
  IndexSection,
  Note,
  OverflowMenu,
  RowActions,
  SectionTabs,
  StateView,
} from '../../patterns'
import { adminUsersApi, PAGE_SIZE } from '../../features/admin-users/api'
import {
  serviceAccountColumns,
  serviceAccountRowActions,
  userColumns,
  userRowActions,
  userRowClass,
} from '../../features/admin-users/columns'
import { AudienceDialog, LinkDialog, SetPasswordDialog } from '../../features/admin-users/dialogs'
import { serviceAccountApi } from '../../features/admin-service-account/api'
import { handoverApi } from '../../features/artifact-handover/api'
import { HandoverDialog } from '../../features/artifact-handover/HandoverDialog'
import {
  OwnedArtifactsWarning,
  ownedCountKey,
  useOwnedCount,
} from '../../features/artifact-handover/OwnedArtifactsWarning'
import {
  BoundAppsWarning,
  CreateServiceAccountDialog,
  DeactivateAccountDialog,
  MintTokenDialog,
  useBoundApps,
  useDirectorySourceChoice,
  useSiteRegistrarChoice,
} from '../../features/admin-service-account/dialogs'
import type { MintRequest } from '../../features/admin-service-account/types'
import { ALL_GROUPS, AddButton, GroupFilter } from '../../features/admin-users/controls'

import { InvitePanel, type InviteForm } from '../../features/admin-users/InvitePanel'
import {
  outsideDomainRefusal,
  refusalText,
  syncGroupsRefusal,
} from '../../features/admin-users/refusals'
import type {
  AdminUser,
  CreatedToken,
  LinkResult,
  ServiceAccount,
  TokenKind,
} from '../../features/admin-users/types'
import { pluralize } from '../../patterns/pluralize'

const SEARCH_DEBOUNCE_MS = 250
const NO_GROUPS: string[] = []

export const Route = createFileRoute('/admin/users')({
  component: AdminUsersRoute,
})

function countText(shown: number, total: number | undefined, narrowed: boolean): string {
  if (narrowed) {
    return shown >= PAGE_SIZE
      ? `${PAGE_SIZE}+ matches — narrow the search to see fewer`
      : pluralize(shown, 'person matches', 'people match')
  }
  if (total !== undefined && shown < total) {
    return `${pluralize(shown, 'person', 'people')} of ${total} — most recent first; search to find the rest`
  }
  return pluralize(shown, 'person', 'people')
}

function AdminUsersRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => adminUsersApi(api), [api])
  const accountsClient = useMemo(() => serviceAccountApi(api), [api])
  const handover = useMemo(() => handoverApi(api), [api])
  const accountsV2 = bootstrap.flags?.guards.service_accounts_v2 === true
  const siteRegistrationOn = bootstrap.switches?.sharepoint_site_registration === true
  const jobsEnabled = bootstrap.flags?.guards.data_app_jobs === true
  const queryClient = useQueryClient()

  const [searchText, setSearchText] = useState('')
  const [accountFilter, setAccountFilter] = useState('')
  const [search, setSearch] = useState('')
  const [group, setGroup] = useState(ALL_GROUPS)
  const [writing, setWriting] = useState<readonly string[]>([])
  const [deactivating, setDeactivating] = useState<AdminUser | null>(null)
  const [resetting, setResetting] = useState<AdminUser | null>(null)
  const [settingPassword, setSettingPassword] = useState<AdminUser | null>(null)
  const [deleting, setDeleting] = useState<AdminUser | null>(null)
  const [deletingSyncGroups, setDeletingSyncGroups] = useState<{
    user: AdminUser
    message: string
  } | null>(null)
  const [linkResult, setLinkResult] = useState<LinkResult | null>(null)
  const [inviting, setInviting] = useState(false)
  const [inviteError, setInviteError] = useState<string | null>(null)
  const [invitingOutside, setInvitingOutside] = useState<{
    form: InviteForm
    message: string
  } | null>(null)
  const [deactivatingAccount, setDeactivatingAccount] = useState<ServiceAccount | null>(null)
  const endingPerson = deactivating ?? deleting
  const personApps = useBoundApps(accountsClient.boundApps, endingPerson?.id ?? null)
  const personArtifacts = useOwnedCount(handover, deactivating?.id ?? null)
  const [reassigning, setReassigning] = useState<{ user: AdminUser; count: number } | null>(null)
  const [creatingAccount, setCreatingAccount] = useState(false)
  const [createError, setCreateError] = useState<string | null>(null)
  const [mintAccount, setMintAccount] = useState<ServiceAccount | null>(null)
  const siteRegistration = useSiteRegistrarChoice(
    accountsClient.siteRegistrarConnections,
    mintAccount?.id ?? null,
    siteRegistrationOn,
  )
  const directorySources = useDirectorySourceChoice(
    accountsClient.directorySources,
    mintAccount !== null,
    accountsV2,
  )
  const [mintError, setMintError] = useState<string | null>(null)
  const [minted, setMinted] = useState<{
    token: CreatedToken
    kind: TokenKind
    account: ServiceAccount
  } | null>(null)
  const [audienceAccount, setAudienceAccount] = useState<ServiceAccount | null>(null)
  const [audienceError, setAudienceError] = useState<string | null>(null)

  useEffect(() => {
    const handle = window.setTimeout(() => setSearch(searchText.trim()), SEARCH_DEBOUNCE_MS)
    return () => window.clearTimeout(handle)
  }, [searchText])

  const groupId = group === ALL_GROUPS ? '' : group
  const users = useQuery({
    queryKey: ['admin-users', 'list', search, groupId],
    queryFn: () => client.list({ search, group_id: groupId }),
    placeholderData: keepPreviousData,
  })
  const summary = useQuery({ queryKey: ['admin-users', 'summary'], queryFn: client.summary })
  const groups = useQuery({ queryKey: ['admin-users', 'groups'], queryFn: client.groups })
  const accounts = useQuery({
    queryKey: ['admin-users', 'service-accounts'],
    queryFn: client.serviceAccounts,
    retry: false,
  })
  const audienceQueries = useQueries({
    queries: (accounts.data ?? []).map((account) => ({
      queryKey: ['admin-users', 'audience', account.id],
      queryFn: () => client.audience(account.id),
    })),
  })

  useEffect(() => {
    if (users.error) toast('Failed to load users', 'error')
  }, [users.error])

  const invalidate = (...key: string[]) =>
    queryClient.invalidateQueries({ queryKey: ['admin-users', ...key] })
  const beginWrite = (id: string) => setWriting((current) => [...current, id])
  const endWrite = (id: string) => setWriting((current) => current.filter((x) => x !== id))
  const failed = (e: Error) => toast('Failed: ' + refusalText(e), 'error')

  const offerHandover = async (user: AdminUser) => {
    try {
      await queryClient.cancelQueries({ queryKey: ownedCountKey(user.id) })
      const owned = await queryClient.fetchQuery({
        queryKey: ownedCountKey(user.id),
        queryFn: () => handover.ownedBy(user.id, null, 1),
        staleTime: 0,
      })
      if (owned.artifact_count > 0) setReassigning({ user, count: owned.artifact_count })
    } catch {
      toast(
        'Could not check which artifacts this person owns. Open the artifact handover page to check.',
        'error',
      )
    }
  }

  const setActive = useMutation({
    mutationFn: ({ user, active }: { user: AdminUser; active: boolean }) =>
      client.setActive(user.id, active),
    onMutate: ({ user }) => beginWrite(user.id),
    onSettled: (_r, _e, { user }) => endWrite(user.id),
    onSuccess: async (_r, { user, active }) => {
      toast(active ? 'User activated' : 'User deactivated', 'success')
      setDeactivating(null)
      const refreshed = invalidate('list')
      if (!active) await offerHandover(user)
      return refreshed
    },
    onError: (e: Error) => {
      failed(e)
      setDeactivating(null)
      return invalidate('list')
    },
  })

  const resetPassword = useMutation({
    mutationFn: (user: AdminUser) => client.resetPassword(user.id),
    onSuccess: (result, user) => {
      setResetting(null)
      if (!result.reset_url) {
        toast(
          result.email_sent
            ? `Reset link emailed to ${user.email}`
            : `The reset link could not be emailed to ${user.email}`,
          result.email_sent ? 'success' : 'error',
        )
        return
      }
      setLinkResult({
        title: 'Password reset link',
        email: user.email,
        url: result.reset_url,
        emailSent: result.email_sent,
        kind: 'reset',
      })
    },
    onError: (e: Error) => {
      setResetting(null)
      failed(e)
    },
  })

  const setPassword = useMutation({
    mutationFn: ({ user, password }: { user: AdminUser; password: string }) =>
      client.setPassword(user.id, password),
    onSuccess: () => {
      setSettingPassword(null)
      toast('Password updated', 'success')
    },
    onError: failed,
  })

  const remove = useMutation({
    mutationFn: ({ user, withSyncGroups }: { user: AdminUser; withSyncGroups: boolean }) =>
      client.remove(user.id, withSyncGroups),
    onSuccess: () => {
      setDeleting(null)
      setDeletingSyncGroups(null)
      toast('User deleted', 'success')
      return Promise.all([invalidate('list'), invalidate('summary')])
    },
    onError: (e: Error, { user, withSyncGroups }) => {
      setDeleting(null)
      setDeletingSyncGroups(null)
      const syncGroups = withSyncGroups ? null : syncGroupsRefusal(e)
      if (syncGroups) setDeletingSyncGroups({ user, message: syncGroups })
      else failed(e)
    },
  })

  const invite = useMutation({
    mutationFn: async ({ form, confirmOutside }: { form: InviteForm; confirmOutside: boolean }) => {
      const user = await client.invite({
        email: form.email,
        name: form.name,
        send_invite: form.sendInvite,
        confirm_outside_domain: confirmOutside,
      })
      const missed: string[] = []
      for (const id of form.groupIds) {
        try {
          await client.addMembership(user.id, id)
        } catch {
          missed.push(id)
        }
      }
      return { user, form, missed }
    },
    onMutate: () => setInviteError(null),
    onSuccess: ({ user, form, missed }) => {
      setInviting(false)
      setInvitingOutside(null)
      const joined = form.groupIds.length - missed.length
      toast(
        joined > 0
          ? `${form.email} invited — in ${pluralize(joined, 'group', 'groups')}`
          : `${form.email} invited`,
        'success',
      )
      if (missed.length > 0) {
        const names = missed
          .map((id) => (groups.data ?? []).find((g) => g.id === id)?.name ?? id)
          .join(', ')
        toast(`Not added to ${names} — do it on their page`, 'error')
      }
      if (user.invite_url) {
        setLinkResult({
          title: 'Invitation link',
          email: form.email,
          url: user.invite_url,
          emailSent: user.invite_email_sent === true,
          kind: 'invite',
        })
      } else if (form.sendInvite && user.invite_email_sent !== true) {
        toast(`The invitation link could not be emailed to ${form.email}`, 'error')
      }
      return Promise.all([invalidate('list'), invalidate('summary'), invalidate('groups')])
    },
    onError: (e: Error, { form, confirmOutside }) => {
      const outside = confirmOutside ? null : outsideDomainRefusal(e)
      setInvitingOutside(outside ? { form, message: outside } : null)
      if (!outside) setInviteError(`Could not invite ${form.email}: ${refusalText(e)}`)
    },
  })

  const toggleAccount = useMutation({
    mutationFn: ({ account, active }: { account: ServiceAccount; active: boolean }) =>
      client.setServiceAccountActive(account.id, active),
    onMutate: ({ account }) => beginWrite(account.id),
    onSettled: (_r, _e, { account }) => endWrite(account.id),
    onSuccess: (_r, { active }) => {
      toast(active ? 'Service account activated' : 'Service account deactivated', 'success')
      setDeactivatingAccount(null)
      return invalidate('service-accounts')
    },
    onError: (e: Error) => {
      failed(e)
      setDeactivatingAccount(null)
      return invalidate('service-accounts')
    },
  })

  const createAccount = useMutation({
    mutationFn: accountsClient.create,
    onMutate: () => setCreateError(null),
    onSuccess: () => {
      setCreatingAccount(false)
      toast('Service account created', 'success')
      return invalidate('service-accounts')
    },
    onError: (e: Error) => setCreateError(refusalText(e)),
  })

  const mint = useMutation({
    mutationFn: ({ account, request }: { account: ServiceAccount; request: MintRequest }) =>
      accountsClient.mintToken(account.id, request),
    onMutate: () => setMintError(null),
    onSuccess: (token, { account, request }) => {
      setMinted({ token, kind: request.kind, account })
      return invalidate('service-accounts')
    },
    onError: (e: Error) => setMintError(refusalText(e)),
  })

  const saveAudience = useMutation({
    mutationFn: (groupIds: string[] | null) =>
      client.saveAudience((audienceAccount as ServiceAccount).id, groupIds),
    onMutate: () => setAudienceError(null),
    onSuccess: () => {
      setAudienceAccount(null)
      toast('Artifact audience saved', 'success')
      return invalidate('audience')
    },
    onError: (e: Error) => setAudienceError(refusalText(e)),
  })

  const createGroup = async (name: string) => {
    const created = await client.createGroup(name)
    await invalidate('groups')
    return created
  }

  const openInvite = () => {
    setInviteError(null)
    void groups.refetch()
    setInviting(true)
  }

  const audienceFor = (id: string) =>
    audienceQueries[(accounts.data ?? []).findIndex((a) => a.id === id)]?.data
  const groupNames = new Map((groups.data ?? []).map((g) => [g.id, g.display_name || g.name]))
  const audiences: Record<string, string[]> = {}
  ;(accounts.data ?? []).forEach((account, index) => {
    const ids = audienceQueries[index]?.data?.group_ids ?? []
    audiences[account.id] = ids.map((id) => groupNames.get(id) ?? id)
  })

  const audienceData = audienceAccount ? audienceFor(audienceAccount.id) : undefined
  const audienceInitial = audienceData ? (audienceData.group_ids ?? NO_GROUPS) : undefined
  const rows = users.data ?? []
  const narrowed = search !== '' || groupId !== ''
  const domains = summary.data?.allowed_domains ?? []
  const googleGroups = summary.data?.google_synced_group_count ?? 0

  const closeMint = () => {
    if (mint.isPending) return
    setMintAccount(null)
    setMinted(null)
    setMintError(null)
  }

  return (
    <IndexPage
      header={{
        title: 'People',
        subtitle: (
          <>
            Every account on this instance, whether the data is reaching it, and the credentials
            issued to it. The groups themselves — and what each one can use — live in{' '}
            <AppLink href="/admin/access">Access</AppLink>.
          </>
        ),
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/users')} />}
      notice={
        domains.length > 0 ? (
          <Note tone="neutral">
            Google Workspace is the identity provider — people sign in with{' '}
            {domains.map((d) => `@${d}`).join(', ')}, and{' '}
            {googleGroups > 0
              ? `${pluralize(googleGroups, 'group is', 'groups are')} synced from it.`
              : 'no groups are synced from it yet.'}{' '}
            <AppLink href="/admin/datasource-credentials">Credentials →</AppLink>{' '}
            <AppLink href="/admin/access">Groups →</AppLink>
          </Note>
        ) : undefined
      }
      sections={
        <>
          <IndexSection
            title="People"
            actions={<AddButton label="+ Invite person" onClick={openInvite} />}
            query={{
              data: users.data,
              isPending: users.isPending,
              isError: users.isError,
              error: users.error,
            }}
            toolbarLabel="Search and filter people"
            search={{
              label: 'Search people',
              placeholder: 'Search people…',
              value: searchText,
              onChange: setSearchText,
              server: true,
            }}
            filter={{
              active: groupId !== '',
              control: <GroupFilter groups={groups.data ?? []} value={group} onChange={setGroup} />,
            }}
            count={{ text: countText(rows.length, summary.data?.total, narrowed) }}
            empty={
              <StateView
                state="empty"
                message="No people yet. Add the first one with + Invite person."
              />
            }
            body={{
              columns: userColumns({
                now: Date.now(),
                writing,
                onToggle: (user, active) =>
                  active ? setActive.mutate({ user, active }) : setDeactivating(user),
              }),
              rowKey: (user) => user.id,
              rowClassName: userRowClass,
              rowActions: (user) => (
                <OverflowMenu
                  label={`Actions for ${user.email}`}
                  items={userRowActions(user, {
                    onResetLink: setResetting,
                    onSetPassword: setSettingPassword,
                    onDelete: setDeleting,
                  })}
                />
              ),
              messages: {
                loading: 'Loading people…',
                empty: 'No people yet.',
                nothingFound: search ? `No matches for "${search}"` : 'No matches',
                failed: users.error ? 'Failed to load people: ' + users.error.message : undefined,
              },
            }}
          />
          <IndexSection
            title="Service accounts"
            meta={pluralize((accounts.data ?? []).length, 'service account', 'service accounts')}
            actions={
              <AddButton
                label="+ New service account"
                onClick={() => {
                  setCreateError(null)
                  setCreatingAccount(true)
                }}
              />
            }
            search={{
              label: 'Filter service accounts',
              placeholder: 'Filter service accounts…',
              value: accountFilter,
              onChange: setAccountFilter,
              searchText: (account) => [account.name ?? '', account.email],
            }}
            query={{
              data: accounts.data,
              isPending: accounts.isPending,
              isError: accounts.isError,
              error: accounts.error,
            }}
            empty={
              <StateView
                state="empty"
                message="No service accounts yet. Add the first one with + New service account."
              />
            }
            body={{
              columns: serviceAccountColumns({
                writing,
                audiences,
                linked: accountsV2,
                onToggle: (account, active) =>
                  active
                    ? toggleAccount.mutate({ account, active })
                    : setDeactivatingAccount(account),
              }),
              rowKey: (account) => account.id,
              rowActions: (account) => (
                <RowActions
                  actions={serviceAccountRowActions(account, {
                    onMint: (a) => {
                      setMintError(null)
                      setMinted(null)
                      setMintAccount(a)
                    },
                    onAudience: (a) => {
                      setAudienceError(null)
                      setAudienceAccount(a)
                    },
                  })}
                />
              ),
              messages: {
                loading: 'Loading service accounts…',
                empty: 'No service accounts yet.',
                failed: accounts.error
                  ? 'Failed to load service accounts: ' + accounts.error.message
                  : undefined,
              },
            }}
          />
        </>
      }
    >
      <ConfirmAction
        open={deactivating !== null}
        title="Deactivate this person?"
        body={
          deactivating
            ? `Deactivate ${deactivating.email}? They will no longer be able to sign in.`
            : undefined
        }
        confirmLabel="Deactivate"
        busy={setActive.isPending}
        confirmDisabled={personApps.blocked}
        onCancel={() => setDeactivating(null)}
        onConfirm={() => deactivating && setActive.mutate({ user: deactivating, active: false })}
      >
        {deactivating && <BoundAppsWarning bound={personApps} action="Deactivating" />}
        {deactivating && <OwnedArtifactsWarning owned={personArtifacts} />}
      </ConfirmAction>
      {reassigning && (
        <HandoverDialog
          key={reassigning.user.id}
          api={api}
          person={{
            id: reassigning.user.id,
            email: reassigning.user.email,
            name: reassigning.user.name,
          }}
          title={`Hand over ${pluralize(reassigning.count, 'artifact')} to…`}
          onClose={() => setReassigning(null)}
        />
      )}
      <ConfirmAction
        open={resetting !== null}
        title="Send a reset link?"
        body={resetting ? `Generate a password-reset link for ${resetting.email}?` : undefined}
        confirmLabel="Generate link"
        tone="primary"
        busy={resetPassword.isPending}
        onCancel={() => setResetting(null)}
        onConfirm={() => resetting && resetPassword.mutate(resetting)}
      />
      <ConfirmAction
        open={deleting !== null}
        title="Delete this account?"
        body={deleting ? `Delete ${deleting.email}? This cannot be undone.` : undefined}
        confirmLabel="Delete account"
        tone="danger"
        busy={remove.isPending}
        confirmDisabled={personApps.blocked}
        onCancel={() => setDeleting(null)}
        onConfirm={() => deleting && remove.mutate({ user: deleting, withSyncGroups: false })}
      >
        {deleting && <BoundAppsWarning bound={personApps} action="Deleting" />}
      </ConfirmAction>
      <ConfirmAction
        open={deletingSyncGroups !== null}
        title="Delete its owned groups too?"
        body={deletingSyncGroups?.message}
        confirmLabel="Delete account and groups"
        tone="danger"
        busy={remove.isPending}
        onCancel={() => setDeletingSyncGroups(null)}
        onConfirm={() =>
          deletingSyncGroups &&
          remove.mutate({ user: deletingSyncGroups.user, withSyncGroups: true })
        }
      />
      <DeactivateAccountDialog
        account={deactivatingAccount}
        loadApps={accountsClient.boundApps}
        busy={toggleAccount.isPending}
        onCancel={() => setDeactivatingAccount(null)}
        onConfirm={() =>
          deactivatingAccount &&
          toggleAccount.mutate({ account: deactivatingAccount, active: false })
        }
      />
      <SetPasswordDialog
        user={settingPassword}
        busy={setPassword.isPending}
        onCancel={() => setSettingPassword(null)}
        onInvalid={(message) => toast(message, 'error')}
        onSubmit={(user, password) => setPassword.mutate({ user, password })}
      />
      <LinkDialog result={linkResult} onClose={() => setLinkResult(null)} />
      <InvitePanel
        open={inviting}
        onOpenChange={setInviting}
        groups={{ data: groups.data, isPending: groups.isPending, isError: groups.isError }}
        busy={invite.isPending}
        error={inviteError}
        onSubmit={(form) => invite.mutate({ form, confirmOutside: false })}
        onCreateGroup={createGroup}
      />
      <ConfirmAction
        open={invitingOutside !== null}
        title="Invite someone outside your sign-in domains?"
        body={invitingOutside?.message}
        confirmLabel="Invite anyway"
        busyLabel="Inviting…"
        tone="primary"
        busy={invite.isPending}
        onCancel={() => setInvitingOutside(null)}
        onConfirm={() =>
          invitingOutside && invite.mutate({ form: invitingOutside.form, confirmOutside: true })
        }
      />
      <CreateServiceAccountDialog
        open={creatingAccount}
        busy={createAccount.isPending}
        error={createError}
        accountsV2={accountsV2}
        jobsEnabled={jobsEnabled}
        policyWritesEnabled={bootstrap.switches?.synced_row_rules === true}
        groups={groups}
        onCancel={() => setCreatingAccount(false)}
        onSubmit={(body) => createAccount.mutate(body)}
      />
      <MintTokenDialog
        account={minted?.account ?? mintAccount}
        busy={mint.isPending}
        error={mintError}
        minted={minted ? { token: minted.token, kind: minted.kind } : null}
        accountsV2={accountsV2}
        siteRegistration={siteRegistration}
        directorySources={directorySources}
        onCancel={closeMint}
        onSubmit={(request) => mintAccount && mint.mutate({ account: mintAccount, request })}
      />
      <AudienceDialog
        account={audienceAccount}
        groups={groups.data}
        initial={audienceInitial}
        busy={saveAudience.isPending}
        error={audienceError}
        onCancel={() => setAudienceAccount(null)}
        onSubmit={(ids) => saveAudience.mutate(ids)}
      />
    </IndexPage>
  )
}

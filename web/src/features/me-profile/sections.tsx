import { Button, ButtonInline, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { AppLink, FactList, Timestamp, type DetailSection, type Fact } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import type { FormSections } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'

import { AccessBody, GroupsBody, PolicyBody } from './access'
import { profileKeys, type EffectiveAccess, type MeProfileApi, type Profile } from './api'
import { ApprovalLevelBody } from './approvalLevel'
import { CommentEmailsBody, NotificationsBody, notificationsMeta } from './notifications'
import { PhoneBody, phoneMeta, type PhoneQueries } from './phone'
import { SetupBundlesBody } from './setupBundles'
import { SHAREPOINT_ACCESS_HELP, SharePointAccessBody } from './sharepointAccess'
import { TokensActions, TokensBody, tokensMeta, type TokensQuery } from './tokens'
import { AccountDetailsBody, TroubleshootingBody } from './troubleshooting'
import { SETTINGS_HREF } from '../settings/nav'
import { pluralize } from '../../patterns/pluralize'

export type AccessQuery = {
  data: EffectiveAccess | undefined
  isPending: boolean
  isError: boolean
  error: unknown
  refetch: () => unknown
}

function ElevationBody({ profile, api }: { profile: Profile; api: MeProfileApi }) {
  const paused = profile.elevation_paused
  const toggle = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () => api.setElevation(!paused),
    onSuccess: () => {
      window.location.reload()
    },
    onError: () => toast.error('Changing admin mode failed.'),
  })
  return (
    <div>
      <p className="tw:m-0 tw:mb-3 tw:text-sm tw:text-muted-foreground">
        {paused
          ? 'Paused in this browser. You see only what your groups give you.'
          : 'On. You can see and change everything in this instance.'}
      </p>
      <Button variant="secondary" disabled={toggle.isPending} onClick={() => toggle.mutate()}>
        {paused ? 'Resume admin mode' : 'Pause admin mode in this browser'}
      </Button>
    </div>
  )
}

function withAction(value: ReactNode, action: ReactNode) {
  return (
    <span className="tw:flex tw:items-center tw:gap-3">
      <span>{value}</span>
      {action}
    </span>
  )
}

export function accountSections({
  profile,
  onEditName,
}: {
  profile: Profile
  onEditName: () => void
}): DetailSection[] {
  const { account, external_identity: identity } = profile
  const facts: Fact[] = [
    {
      key: 'name',
      label: 'Display name',
      value: withAction(
        account.name || '—',
        <ButtonInline color="link" onClick={onEditName}>
          Edit
        </ButtonInline>,
      ),
    },
    { key: 'email', label: 'Email', value: account.email },
  ]
  if (account.can_change_password)
    facts.push({
      key: 'password',
      label: 'Password',
      value: withAction(
        '••••••••',
        <AppLink href="/auth/password/change">Change password</AppLink>,
      ),
    })
  facts.push({
    key: 'since',
    label: 'Member since',
    value: <Timestamp value={account.created_at} dateOnly />,
  })
  if (profile.is_admin) facts.push({ key: 'role', label: 'Role', value: 'Administrator' })
  facts.push({
    key: 'groups',
    label: 'Groups',
    value: (
      <AppLink href={SETTINGS_HREF.access}>
        {pluralize(profile.memberships.length, 'group', 'groups')}
      </AppLink>
    ),
  })
  if (identity)
    facts.push({
      key: 'identity',
      label: 'Linked identity',
      value: `${identity.provider_type} · ${identity.subject}`,
    })
  return [
    {
      id: 'account',
      title: 'Account',
      body: <FactList facts={facts} layout="columns" />,
    },
  ]
}

export function accessSections({
  profile,
  api,
  brand,
  access,
  connections,
  form,
}: {
  profile: Profile
  api: MeProfileApi
  brand: string
  access: AccessQuery
  connections: ReadonlySet<string> | null
  form: FormSections
}): DetailSection[] {
  const sections: DetailSection[] = []
  if (profile.is_admin)
    sections.push({
      id: 'admin-mode',
      title: 'Admin mode',
      meta: profile.elevation_paused ? 'Paused' : 'Active',
      body: <ElevationBody profile={profile} api={api} />,
    })
  sections.push(
    {
      id: 'groups',
      title: 'Groups',
      meta: pluralize(profile.memberships.length, 'group', 'groups'),
      description: `Everything you can reach in ${brand} comes from a group you belong to.`,
      body: <GroupsBody memberships={profile.memberships} />,
    },
    {
      id: 'access',
      title: 'Resources',
      description: 'What those groups give you, and which group brings each one.',
      body: <AccessBody query={access} connections={connections} />,
    },
  )
  if (profile.approval_level)
    sections.push({
      id: 'approval-level',
      title: 'Agent approvals',
      body: <ApprovalLevelBody profile={profile} api={api} form={form} />,
    })
  if (profile.sharepoint_access_refresh)
    sections.push({
      id: 'sharepoint-access',
      title: 'SharePoint documents',
      description: SHAREPOINT_ACCESS_HELP,
      body: <SharePointAccessBody api={api} />,
    })
  if (access.data && access.data.tables.length > 0)
    sections.push({
      id: 'policy',
      title: 'Rows you see in each table',
      collapsible: 'closed',
      body: <PolicyBody access={access.data} />,
    })
  return sections
}

export function notificationSections({
  profile,
  api,
  brand,
  phone,
  form,
  sources,
}: {
  profile: Profile
  api: MeProfileApi
  brand: string
  phone: PhoneQueries
  form: FormSections
  sources: { watches: boolean; personalAgent: boolean; personalAgentHref: string; inbox: boolean }
}): DetailSection[] {
  const sections: DetailSection[] = [
    {
      id: 'notifications',
      title: 'Channels',
      meta: notificationsMeta(profile),
      description: (
        <>
          {brand} uses these when a long-running analysis finishes or needs your input.
          {sources.inbox ? (
            <>
              {' '}
              Everything also arrives in your <AppLink href="/inbox">Inbox</AppLink>.
            </>
          ) : null}
        </>
      ),
      body: <NotificationsBody profile={profile} api={api} brand={brand} />,
    },
  ]
  if (profile.artifact_comment_emails)
    sections.push({
      id: 'comment-emails',
      title: 'Artifact comments',
      body: <CommentEmailsBody profile={profile} api={api} form={form} />,
    })
  if (profile.voice_enabled)
    sections.push({
      id: 'phone',
      title: 'Phone',
      meta: phoneMeta(phone),
      body: <PhoneBody api={api} brand={brand} profile={profile} queries={phone} form={form} />,
    })
  const facts: Fact[] = []
  if (sources.watches)
    facts.push({
      key: 'watches',
      label: 'Artifacts you watch',
      value: <AppLink href="/me/artifact-watches">Manage watches</AppLink>,
    })
  if (sources.personalAgent)
    facts.push({
      key: 'agent',
      label: 'Changes to artifacts you follow',
      value: <AppLink href={sources.personalAgentHref}>Artifact updates</AppLink>,
    })
  if (facts.length > 0)
    sections.push({
      id: 'sources',
      title: 'What reaches you',
      body: <FactList facts={facts} layout="columns" />,
    })
  return sections
}

export function apiSections({
  profile,
  api,
  brand,
  tokens,
  creatingToken,
  onCreateToken,
  onCreateTokenClose,
}: {
  profile: Profile
  api: MeProfileApi
  brand: string
  tokens: TokensQuery
  creatingToken: boolean
  onCreateToken: () => void
  onCreateTokenClose: () => void
}): DetailSection[] {
  return [
    {
      id: 'tokens',
      title: 'Personal access tokens',
      meta: tokensMeta(tokens.data),
      actions: <TokensActions onCreate={onCreateToken} />,
      description: (
        <>
          Tokens let the <code>agnes</code> CLI, scripts and editors act as you. Treat each one like
          a password. To set up the CLI or an editor, see{' '}
          <AppLink href="/home#connect">Take {brand} to your tools</AppLink>.
        </>
      ),
      body: (
        <TokensBody
          api={api}
          brand={brand}
          query={tokens}
          creating={creatingToken}
          onCreateClose={onCreateTokenClose}
        />
      ),
    },
    {
      id: 'cowork-setup-bundles',
      title: 'Cowork setup bundles',
      description:
        'A bundle appears here until it is exchanged, revoked, or expires. Match its prefix to its Agnes Cowork Setup (auto-generated) token above.',
      body: <SetupBundlesBody api={api} />,
    },
    profile.is_admin || profile.debug_auth_enabled
      ? {
          id: 'troubleshooting',
          title: 'Troubleshooting',
          collapsible: 'closed',
          body: <TroubleshootingBody profile={profile} api={api} />,
        }
      : {
          id: 'troubleshooting',
          title: 'Account details',
          description: 'If an admin asks for your account details, these are the ones they need.',
          collapsible: 'closed',
          body: <AccountDetailsBody profile={profile} />,
        },
  ]
}

export function DisplayNameDialog({
  open,
  profile,
  api,
  onClose,
}: {
  open: boolean
  profile: Profile
  api: MeProfileApi
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const [name, setName] = useState(profile.account.name ?? '')
  const save = useMutation({
    mutationFn: () => api.setDisplayName(name.trim()),
    onSuccess: async () => {
      toast.success('Display name saved')
      onClose()
      await queryClient.invalidateQueries({ queryKey: profileKeys.profile, exact: true })
    },
    onError: () => toast.error('Saving the display name failed.'),
  })
  return (
    <DialogShell
      open={open}
      title="Edit display name"
      body="Shown to other people in place of your email."
      initialFocusId="display-name"
      onDismiss={onClose}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={save.isPending}>
            Cancel
          </Button>
          <Button variant="primary" onClick={() => save.mutate()} disabled={save.isPending}>
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="display-name">Display name</Label>
        <TextInput
          id="display-name"
          maxLength={120}
          value={name}
          onValueChange={(value) => setName(String(value))}
        />
      </FormGroup>
    </DialogShell>
  )
}

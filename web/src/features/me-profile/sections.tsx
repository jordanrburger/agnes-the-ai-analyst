import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import {
  AppLink,
  FactList,
  Timestamp,
  type DetailHeader,
  type DetailSection,
  type Fact,
} from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import type { FormSections } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { plural } from '../admin-users/format'
import { AccessBody, accessMeta, GroupsBody, PolicyBody } from './access'
import { profileKeys, type EffectiveAccess, type MeProfileApi, type Profile } from './api'
import { NotificationsBody, notificationsMeta } from './notifications'
import { PhoneBody, phoneMeta, type PhoneQueries } from './phone'
import { SharePointAccessBody } from './sharepointAccess'
import { TokensActions, TokensBody, tokensMeta, type TokensQuery } from './tokens'
import { TroubleshootingBody } from './troubleshooting'

export type AccessQuery = {
  data: EffectiveAccess | undefined
  isPending: boolean
  isError: boolean
  error: unknown
}

export function profileHeader(profile: Profile, onEditName: () => void): DetailHeader {
  return {
    eyebrow: 'Your account',
    title: profile.account.name || profile.account.email,
    subtitle: profile.account.name ? profile.account.email : undefined,
    secondaryAction: (
      <Button variant="secondary" onClick={onEditName}>
        Edit display name
      </Button>
    ),
  }
}

function ElevationBody({ profile, api }: { profile: Profile; api: MeProfileApi }) {
  const paused = profile.elevation_paused
  const toggle = useMutation({
    mutationFn: () => api.setElevation(!paused),
    onSuccess: () => {
      window.location.reload()
    },
    onError: () => toast.error('Changing admin mode failed.'),
  })
  return (
    <div>
      <p>
        {paused
          ? 'Paused for this browser — running on your explicit grants.'
          : 'Active — every access check short-circuits to allow.'}
      </p>
      <Button variant="secondary" disabled={toggle.isPending} onClick={() => toggle.mutate()}>
        {paused ? 'Re-enable admin mode' : 'Pause admin mode for this browser'}
      </Button>
    </div>
  )
}

export function profileSections({
  profile,
  api,
  brand,
  access,
  tokens,
  phone,
  form,
  creatingToken,
  onCreateToken,
  onCreateTokenClose,
}: {
  profile: Profile
  api: MeProfileApi
  brand: string
  access: AccessQuery
  tokens: TokensQuery
  phone: PhoneQueries
  form: FormSections
  creatingToken: boolean
  onCreateToken: () => void
  onCreateTokenClose: () => void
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
      meta: plural(profile.memberships.length, 'group', 'groups'),
      body: (
        <div>
          <p>Everything you can reach in {brand} is granted to a group you belong to.</p>
          <GroupsBody memberships={profile.memberships} />
        </div>
      ),
    },
    {
      id: 'access',
      title: 'Access',
      meta: accessMeta(access.data),
      body: (
        <div>
          <p>The resources those groups actually carry, and which group brings each one.</p>
          <AccessBody query={access} />
        </div>
      ),
    },
  )
  if (profile.sharepoint_access_refresh)
    sections.push({
      id: 'sharepoint-access',
      title: 'SharePoint documents',
      body: <SharePointAccessBody api={api} />,
    })
  if (access.data && access.data.tables.length > 0)
    sections.push({
      id: 'policy',
      title: 'What Agnes shows in each table',
      body: <PolicyBody access={access.data} />,
    })
  sections.push(
    {
      id: 'notifications',
      title: 'Notifications',
      meta: notificationsMeta(profile),
      body: (
        <div>
          <p>Where {brand} reaches you when a long-running analysis finishes or needs input.</p>
          <NotificationsBody profile={profile} api={api} brand={brand} />
        </div>
      ),
    },
    {
      id: 'tokens',
      title: 'Personal Authentication Tokens',
      meta: tokensMeta(tokens.data),
      actions: <TokensActions onCreate={onCreateToken} />,
      body: (
        <div>
          <p>
            Bearer tokens for the API and CLI (the <code>agnes</code> commands) — not LLM tokens.
          </p>
          <TokensBody
            api={api}
            query={tokens}
            creating={creatingToken}
            onCreateClose={onCreateTokenClose}
          />
        </div>
      ),
    },
  )
  if (profile.voice_enabled)
    sections.push({
      id: 'phone',
      title: 'Phone',
      meta: phoneMeta(phone),
      body: <PhoneBody api={api} brand={brand} profile={profile} queries={phone} form={form} />,
    })
  sections.push({
    id: 'troubleshooting',
    title: 'Troubleshooting',
    collapsible: 'closed',
    body: <TroubleshootingBody profile={profile} api={api} />,
  })
  return sections
}

export function profileAside(profile: Profile, access: AccessQuery): DetailSection[] {
  const { account, external_identity: identity } = profile
  const facts: Fact[] = [
    { key: 'email', label: 'Email', value: account.email },
    { key: 'name', label: 'Display name', value: account.name || '—' },
    {
      key: 'since',
      label: 'Member since',
      value: <Timestamp value={account.created_at} dateOnly />,
    },
    { key: 'groups', label: 'Groups', value: String(profile.memberships.length) },
  ]
  if (access.data)
    facts.push({ key: 'resources', label: 'Resources', value: String(access.data.items.length) })
  if (profile.is_admin) facts.push({ key: 'admin', label: 'Administrator', value: 'Yes' })
  if (identity)
    facts.push({
      key: 'identity',
      label: 'Linked identity',
      value: `${identity.provider_type} · ${identity.subject}`,
    })
  return [
    {
      id: 'glance',
      title: 'At a glance',
      frame: true,
      body: <FactList facts={facts} layout="rows" />,
    },
    {
      id: 'elsewhere',
      title: 'Elsewhere',
      frame: true,
      body: (
        <ul>
          <li>
            <AppLink href="/me/activity">Your activity</AppLink>
          </li>
          <li>
            <AppLink href="/library?stack=in_stack">Your stack</AppLink>
          </li>
          <li>
            <AppLink href="/library">Library</AppLink>
          </li>
        </ul>
      ),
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
          onChange={(value) => setName(String(value))}
        />
      </FormGroup>
    </DialogShell>
  )
}

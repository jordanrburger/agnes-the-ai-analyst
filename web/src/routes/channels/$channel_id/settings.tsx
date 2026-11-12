import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ApiError } from '../../../api/errors'
import {
  channelPath,
  channelsApi,
  type Channel,
  type ChannelMember,
  type ChannelScopeItem,
  type ChannelsClient,
} from '../../../features/channels/api'
import { channelErrorText } from '../../../features/channels/errors'
import { MembersSection } from '../../../features/channels/MembersSection'
import { Note, StateView, type PageHeaderStatus } from '../../../patterns'
import {
  FormPage,
  type DangerAction,
  type FormPageSection,
  type FormValues,
} from '../../../patterns/FormPage'
import { toast } from '../../../patterns/toast'

export const Route = createFileRoute('/channels/$channel_id/settings')({
  component: ChannelSettingsRoute,
})

interface SettingsData {
  channel: Channel
  members: ChannelMember[]
  scope: ChannelScopeItem[] | null
}

async function load(client: ChannelsClient, id: string): Promise<SettingsData> {
  const [channel, members] = await Promise.all([client.get(id), client.members(id)])
  const scope = await client.scope(id).catch(() => null)
  return { channel, members, scope }
}

function ScopeList({ scope }: { scope: ChannelScopeItem[] | null }) {
  if (scope === null) {
    return (
      <StateView state="blocked" message="The list of data is not available to you right now." />
    )
  }
  if (scope.length === 0) {
    return (
      <StateView
        state="empty"
        message="No tables or collections: the agent uses none in this channel."
      />
    )
  }
  return (
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
      {scope.map((item) => (
        <li key={`${item.resource_type}:${item.resource_id}`}>
          <strong>{item.resource_type === 'collection' ? 'Collection' : 'Table'}</strong>{' '}
          {item.resource_id}
          {item.declared_resource_type === 'data_package' && (
            <span className="tw:opacity-70"> · from data package {item.declared_resource_id}</span>
          )}
        </li>
      ))}
    </ul>
  )
}

function statusFor(channel: Channel): PageHeaderStatus | undefined {
  if (channel.status === 'archived') return { label: 'Archived', tone: 'stopped' }
  if (channel.status === 'sealed') return { label: 'Sealed', tone: 'failed' }
  if (channel.status === 'blocked') return { label: 'Agent paused', tone: 'needs-you' }
  if (channel.status === 'agent_unavailable')
    return { label: 'Agent unavailable', tone: 'unavailable' }
  return undefined
}

function ChannelSettingsRoute() {
  const { api } = Route.useRouteContext()
  const { channel_id: channelId } = Route.useParams()
  const client = useMemo(() => channelsApi(api), [api])
  const queryClient = useQueryClient()
  const queryKey = ['channels', 'settings', channelId]
  const query = useQuery({ queryKey, queryFn: () => load(client, channelId), retry: false })
  const refresh = () => queryClient.invalidateQueries({ queryKey: ['channels'] })

  const run = async (action: () => Promise<unknown>): Promise<void> => {
    try {
      await action()
    } catch (error) {
      if (error instanceof ApiError && error.fieldErrors.length > 0) throw error
      throw new Error(channelErrorText(error), { cause: error })
    }
  }

  const sections = (data: SettingsData): FormPageSection[] => {
    const { channel } = data
    const manager = channel.role === 'owner' || channel.role === 'manager'
    const editable = manager && channel.status !== 'archived'
    return [
      editable
        ? {
            id: 'general',
            title: 'Name and purpose',
            fields: [
              { kind: 'text', name: 'name', label: 'Name', required: true, maxLength: 120 },
              { kind: 'multiline', name: 'description', label: 'What it is for', maxLength: 2000 },
            ],
            values: { name: channel.name, description: channel.description },
            revision: `${channel.name}\n${channel.description}`,
            submitLabel: 'Save',
            disableSubmitUntilDirty: true,
            onSubmit: (values: FormValues) =>
              run(async () => {
                await client.rename(channelId, {
                  name: String(values.name ?? '').trim(),
                  description: String(values.description ?? '').trim(),
                })
                await refresh()
                toast.success('Saved.')
              }),
          }
        : {
            id: 'general',
            title: 'Name and purpose',
            fields: [
              { kind: 'readonly', name: 'name', label: 'Name', value: channel.name },
              {
                kind: 'readonly',
                name: 'description',
                label: 'What it is for',
                value: channel.description || 'Not set.',
              },
            ],
            values: {},
            onSubmit: async () => undefined,
          },
      {
        id: 'members',
        title: 'Members',
        description: 'Everyone here reads every thread. Only an owner can change a role.',
        body: () => (
          <MembersSection
            channel={channel}
            members={data.members}
            client={client}
            onChanged={refresh}
            onLeft={() => window.location.assign('/chat')}
          />
        ),
      },
      {
        id: 'scope',
        title: 'Data the agent may use',
        description:
          'Fixed when the channel was created. To use different data, create a new channel.',
        body: () => <ScopeList scope={data.scope} />,
      },
    ]
  }

  const danger = (data: SettingsData): DangerAction[] => {
    const { channel } = data
    const actions: DangerAction[] = []
    const manager = channel.role === 'owner' || channel.role === 'manager'
    if (manager && channel.status !== 'archived') {
      actions.push({
        id: 'archive',
        title: 'Archive this channel',
        description:
          'It becomes read-only for everyone and the agent stops. This cannot be undone.',
        actionLabel: 'Archive channel',
        confirmTitle: 'Archive this channel?',
        confirmBody:
          'Nobody can post any more and a running answer is dropped. This cannot be undone.',
        confirmLabel: 'Archive',
        busyLabel: 'Archiving…',
        onConfirm: () =>
          run(async () => {
            await client.archive(channelId)
            await refresh()
            toast.success('Channel archived.')
          }),
      })
    }
    if (channel.role === 'owner') {
      actions.push({
        id: 'delete',
        title: 'Delete this channel',
        description:
          'Erases the channel with all of its threads and messages for good. Only owners can do this.',
        actionLabel: 'Delete channel',
        confirmTitle: 'Delete this channel for good?',
        confirmBody: 'Every thread and message is erased and cannot be recovered.',
        confirmLabel: 'Delete',
        busyLabel: 'Deleting…',
        onConfirm: () =>
          run(async () => {
            await client.remove(channelId)
            window.location.assign('/chat')
          }),
      })
    }
    return actions
  }

  return (
    <FormPage<SettingsData>
      query={query}
      header={(data) => ({
        eyebrow: 'Channel settings',
        title: data.channel.name,
        subtitle: data.channel.agent_name ? `With ${data.channel.agent_name}` : undefined,
        back: { href: channelPath(channelId), label: 'Back to the channel' },
        status: statusFor(data.channel),
      })}
      notes={({ channel }) => (
        <>
          {channel.status === 'sealed' && (
            <Note tone="danger">
              A restriction was added to data this channel uses, so its history is hidden from
              everyone and the agent is paused.
              {channel.sealed_items && channel.sealed_items.length > 0
                ? ` Restricted: ${channel.sealed_items.join(', ')}.`
                : ''}
            </Note>
          )}
          {channel.status === 'blocked' && (
            <Note tone="warn">
              A member lost access to part of this channel’s data, so the agent is paused for
              everyone. Restore their access or remove them.
              {channel.problems && channel.problems.length > 0
                ? ` ${channel.problems
                    .map(
                      (p) =>
                        `${p.email ?? p.user_id}${p.items?.length ? ` (${p.items.join(', ')})` : ''}`,
                    )
                    .join('; ')}.`
                : ''}
            </Note>
          )}
        </>
      )}
      sections={sections}
      danger={danger}
      loading="Loading the channel"
      failed={
        query.error instanceof ApiError &&
        (query.error.status === 404 || query.error.status === 403) ? (
          <StateView
            state="not_found"
            message="This channel does not exist, or you are not a member of it."
          />
        ) : (
          <StateView state="failed" message="Failed to load the channel. Reload to try again." />
        )
      }
    />
  )
}

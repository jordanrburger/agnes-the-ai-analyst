import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import {
  channelPath,
  channelsApi,
  NEW_CHANNEL_PATH,
  settingsPath,
  type AgentOption,
  type Channel,
  type ChannelsClient,
  type ScopeOptions,
} from '../../features/channels/api'
import { channelErrorText } from '../../features/channels/errors'
import { picksFrom, ScopePicker } from '../../features/channels/ScopePicker'
import { Note, StateView } from '../../patterns'
import { FormPage, type FormPageSection, type FormValues } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'

interface NewChannelSearch {
  agent?: string
}

function validateSearch(raw: Record<string, unknown>): NewChannelSearch {
  return typeof raw.agent === 'string' && raw.agent !== '' ? { agent: raw.agent } : {}
}

export const Route = createFileRoute('/channels/new')({
  validateSearch,
  component: NewChannelRoute,
})

interface NewChannelData {
  agents: AgentOption[]
  agent: AgentOption | null
  scope: ScopeOptions | null
}

async function load(client: ChannelsClient, agentRef: string | undefined): Promise<NewChannelData> {
  const agents = await client.agentOptions()
  const agent = agentRef
    ? (agents.find((a) => a.id === agentRef || a.slug === agentRef) ?? null)
    : null
  const scope = agent ? await client.scopeOptions(agent.id) : null
  return { agents, agent, scope }
}

function NewChannelRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => channelsApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const { agent: agentRef } = Route.useSearch()
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [created, setCreated] = useState<Channel | null>(null)

  const query = useQuery({
    queryKey: ['channels', 'new', agentRef ?? ''],
    queryFn: () => load(client, agentRef),
    retry: false,
  })

  const chooseAgent = async (values: FormValues) => {
    const chosen = String(values.agent ?? '')
    if (chosen === '') throw new Error('Choose an agent.')
    setSelected(new Set())
    await navigate({ to: NEW_CHANNEL_PATH, search: { agent: chosen }, ignoreBlocker: true })
  }

  const create = async (data: NewChannelData, values: FormValues) => {
    if (!data.agent) return
    try {
      const channel = await client.create({
        name: String(values.name ?? '').trim(),
        description: String(values.description ?? '').trim(),
        agent: data.agent.id,
        scope: picksFrom(selected),
      })
      await queryClient.invalidateQueries({ queryKey: ['channels'] })
      toast.success('Channel created.')
      setCreated(channel)
    } catch (error) {
      if (error instanceof ApiError && error.fieldErrors.length > 0) throw error
      throw new Error(channelErrorText(error), { cause: error })
    }
  }

  const sections = (data: NewChannelData): FormPageSection[] => {
    if (created) return []
    if (!data.agent || !data.scope) {
      return [
        {
          id: 'agent',
          title: 'Agent',
          description:
            'The one agent that answers in this channel. Only agents their owner allows in channels are listed.',
          fields: [
            {
              kind: 'select',
              name: 'agent',
              label: 'Agent',
              required: true,
              options: data.agents.map((a) => ({
                value: a.id,
                label: a.name,
                hint: a.description ?? undefined,
              })),
            },
          ],
          values: { agent: data.agents[0]?.id ?? '' },
          submitLabel: 'Continue',
          submitDisabled: data.agents.length === 0,
          onSubmit: chooseAgent,
        },
      ]
    }
    const scope = data.scope
    return [
      {
        id: 'channel',
        title: 'Channel',
        fields: [
          { kind: 'readonly', name: 'agent', label: 'Agent', value: data.agent.name },
          { kind: 'text', name: 'name', label: 'Name', required: true, maxLength: 120 },
          {
            kind: 'multiline',
            name: 'description',
            label: 'What it is for',
            maxLength: 2000,
            help: 'Optional. Shown to every member.',
          },
        ],
        values: { name: '', description: '' },
        submitLabel: 'Create channel',
        submitDisabled: selected.size === 0,
        onSubmit: (values) => create(data, values),
      },
      {
        id: 'scope',
        title: 'Data the agent may use',
        description:
          'Fixed when the channel is created. Everyone you add later must be able to read all of it, and the agent only ever uses data every member may read.',
        body: (onDirtyChange) => (
          <ScopePicker
            options={scope}
            selected={selected}
            onChange={(next) => {
              setSelected(next)
              onDirtyChange(next.size > 0)
            }}
          />
        ),
      },
    ]
  }

  return (
    <FormPage<NewChannelData>
      query={query}
      header={() => ({
        eyebrow: 'Channels',
        title: 'New channel',
        subtitle: 'A shared conversation space for a team and one agent.',
        back: { href: '/agents', label: 'Agents' },
      })}
      notes={(data) => (
        <>
          {created && (
            <Note
              tone="neutral"
              actions={[
                { label: 'Open channel', href: channelPath(created.id) },
                { label: 'Settings', href: settingsPath(created.id) },
              ]}
            >
              <strong>{created.name}</strong> is ready. Add the people who should take part from its
              settings.
            </Note>
          )}
          {!created && data.agents.length === 0 && (
            <Note tone="warn" action={{ label: 'Your agents', href: '/agents' }}>
              No agent can be seated yet. An agent’s owner allows it in channels from the agent’s
              page, and you need permission to run it.
            </Note>
          )}
          {!created && agentRef !== undefined && data.agent === null && (
            <Note tone="warn">
              That agent is not available for channels. Pick one from the list.
            </Note>
          )}
        </>
      )}
      sections={sections}
      loading="Loading the channel form"
      failed={<StateView state="failed" message="Could not load the channel form." />}
    />
  )
}

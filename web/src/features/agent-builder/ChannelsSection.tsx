import { Button, Checkbox, FormGroup } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { AppLink, ConfirmAction, Note, StateView } from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import {
  channelsApi,
  channelsError,
  channelsHidden,
  channelsSummary,
  otherChannelsWords,
  turnOffWarning,
} from '../agent-settings/channels'
import { useSectionLink } from '../agent-settings/sectionLink'

export interface ChannelsSectionProps {
  api: ApiClient
  agentId: string
  number: number
}

export function ChannelsSection({ api, agentId, number }: ChannelsSectionProps) {
  const link = useSectionLink('channels')
  const client = useMemo(() => channelsApi(api), [api])
  const queryClient = useQueryClient()
  const key = ['agent-builder', 'channels', agentId] as const
  const allowance = useQuery({
    queryKey: key,
    queryFn: () => client.get(agentId),
    retry: false,
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirmOff, setConfirmOff] = useState(false)

  if (allowance.error && channelsHidden(allowance.error)) return null
  const data = allowance.isPending ? undefined : (allowance.data ?? null)

  const apply = (allowed: boolean) => {
    setConfirmOff(false)
    setBusy(true)
    setError(null)
    client
      .set(agentId, allowed)
      .then((fresh) => queryClient.setQueryData(key, fresh))
      .catch((failure: unknown) => setError(channelsError(failure)))
      .finally(() => setBusy(false))
  }
  const change = (allowed: boolean) => {
    if (!allowed && (data?.channel_count ?? 0) > 0) setConfirmOff(true)
    else apply(allowed)
  }

  const body = () => {
    if (data === undefined) return <StateView state="loading" message="Loading…" />
    if (data === null)
      return (
        <Note tone="danger" role="alert">
          {channelsError(allowance.error)}
        </Note>
      )
    const others = otherChannelsWords(data)
    return (
      <>
        <FormGroup>
          <Checkbox
            checked={data.allowed}
            disabled={busy}
            onCheckedChange={(on) => change(on === true)}
          >
            Allow this agent in team channels
          </Checkbox>
          <FormGroup.Help>
            Allowing it lets a team seat this agent in a shared channel, where it answers on its
            members’ budgets. Turning it off stops the agent in every channel at once.
          </FormGroup.Help>
        </FormGroup>
        {(data.channels ?? []).map((channel) => (
          <BuilderItem
            key={channel.id}
            title={
              <AppLink href={`/chat?channel=${encodeURIComponent(channel.id)}`}>
                {channel.name}
              </AppLink>
            }
          >
            {null}
          </BuilderItem>
        ))}
        {others && <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{others}</p>}
        {data.allowed && (
          <div>
            <Button variant="secondary" asChild>
              <AppLink href={`/channels/new?agent=${encodeURIComponent(agentId)}`}>
                New channel with this agent
              </AppLink>
            </Button>
          </div>
        )}
        {error && (
          <Note tone="danger" role="alert">
            {error}
          </Note>
        )}
        <ConfirmAction
          open={confirmOff}
          title="Turn off team channels?"
          body={turnOffWarning(data.channel_count)}
          confirmLabel="Turn off"
          busy={busy}
          onCancel={() => setConfirmOff(false)}
          onConfirm={() => apply(false)}
        />
      </>
    )
  }

  return (
    <BuilderSection {...link} number={number} title="Team channels" summary={channelsSummary(data)}>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Let teams seat this agent in shared channels and see where it already sits.
      </p>
      {body()}
    </BuilderSection>
  )
}

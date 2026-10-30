import { Badge } from '@keboola/design'
import { useState } from 'react'
import {
  AppLink,
  ConfirmAction,
  ListRow,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  RowActions,
  StateView,
  StatusMark,
  type RowAction,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import {
  describeChannel,
  type AgentNames,
  type WatchChannel,
} from '../artifacts-filters/watchChannelApi'
import type { ArtifactWatchesApi } from './api'
import { deliveryLine, runLine, testResultLine, type Line } from './text'

export interface ChannelListProps {
  api: ArtifactWatchesApi
  channels: WatchChannel[]
  agentNames: AgentNames
  agentsAvailable: boolean
  onChanged: () => void
}

export function ChannelList({
  api,
  channels,
  agentNames,
  agentsAvailable,
  onChanged,
}: ChannelListProps) {
  const [removing, setRemoving] = useState<WatchChannel | null>(null)
  const [busy, setBusy] = useState(false)

  if (!channels.length)
    return <StateView state="empty" message="No channels yet — create one below." />

  const remove = async () => {
    if (!removing) return
    setBusy(true)
    try {
      await api.removeChannel(removing.id)
      toast.success('Channel removed')
      setRemoving(null)
      onChanged()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <LongList
        rows={channels}
        noun={{ one: 'channel', other: 'channels' }}
        searchFrom={QUICK_FILTER_THRESHOLD}
        matches={(channel, term) =>
          matchesAllTerms([channel.name ?? '', describeChannel(channel, agentNames)], term)
        }
      >
        {(visible, state) =>
          state === 'nothing_found' ? (
            <StateView state="nothing_found" message="No channels match your search." />
          ) : (
            <div className="tw:flex tw:flex-col">
              {visible.map((channel) => (
                <ChannelRow
                  key={channel.id}
                  api={api}
                  channel={channel}
                  agentNames={agentNames}
                  agentsAvailable={agentsAvailable}
                  onChanged={onChanged}
                  onRemove={() => setRemoving(channel)}
                />
              ))}
            </div>
          )
        }
      </LongList>
      <ConfirmAction
        open={removing !== null}
        title="Remove this channel?"
        body="Every watch that uses it stops too."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={busy}
        onCancel={() => setRemoving(null)}
        onConfirm={() => void remove()}
      />
    </>
  )
}

interface ChannelRowProps {
  api: ArtifactWatchesApi
  channel: WatchChannel
  agentNames: AgentNames
  agentsAvailable: boolean
  onChanged: () => void
  onRemove: () => void
}

function ChannelRow({
  api,
  channel,
  agentNames,
  agentsAvailable,
  onChanged,
  onRemove,
}: ChannelRowProps) {
  const [testing, setTesting] = useState(false)
  const [result, setResult] = useState<Line | null>(null)
  const active = channel.active !== false
  const delivery = deliveryLine(channel)
  const run = runLine(channel, agentsAvailable)

  const sendTest = async () => {
    setTesting(true)
    setResult({ text: 'Sending a test…', failed: false })
    try {
      setResult(testResultLine(await api.testChannel(channel.id)))
    } catch (e) {
      setResult({ text: e instanceof Error ? e.message : String(e), failed: true })
    } finally {
      setTesting(false)
    }
  }

  const update = async (patch: { is_default?: boolean; active?: boolean }) => {
    try {
      await api.updateChannel(channel.id, patch)
      onChanged()
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e))
    }
  }

  const actions: RowAction[] = [
    { label: 'Test', disabled: testing, onClick: () => void sendTest() },
    ...(channel.is_default
      ? []
      : [{ label: 'Make default', onClick: () => void update({ is_default: true }) }]),
    { label: active ? 'Pause' : 'Resume', onClick: () => void update({ active: !active }) },
    { label: 'Remove', tone: 'danger', onClick: onRemove },
  ]

  return (
    <ListRow
      interactive={false}
      clamp={6}
      mark={!active ? <StatusMark tone="paused" compact /> : undefined}
      title={
        <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
          {channel.name}
          {!active && ' (paused)'}
          {channel.is_default && (
            <Badge variant="pill" color="blue-inverse">
              <span title="Watch on the artifacts list uses this one">Default</span>
            </Badge>
          )}
        </span>
      }
      sub={
        <span className="tw:flex tw:flex-col tw:gap-1">
          <span>
            {describeChannel(channel, agentNames)} · {channel.watch_count ?? 0} watched
          </span>
          <LineText line={delivery} />
          {run && (
            <span className={run.failed ? 'tw:text-destructive' : undefined}>
              {run.text}
              {run.sessionId && (
                <>
                  {' · '}
                  <AppLink href={`/chat?session=${encodeURIComponent(run.sessionId)}`}>
                    Open the agent's answer
                  </AppLink>
                </>
              )}
            </span>
          )}
          {result && (
            <span role="status">
              <LineText line={result} />
            </span>
          )}
        </span>
      }
      action={<RowActions actions={actions} />}
    />
  )
}

function LineText({ line }: { line: Line }) {
  return <span className={line.failed ? 'tw:text-destructive' : undefined}>{line.text}</span>
}

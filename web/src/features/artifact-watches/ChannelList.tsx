import { Badge } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  AppLink,
  ConfirmAction,
  ListRow,
  LongList,
  matchesAllTerms,
  QUICK_FILTER_THRESHOLD,
  OverflowMenu,
  RowActions,
  StateView,
  StatusMark,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import {
  describeChannel,
  type AgentNames,
  type WatchChannel,
} from '../artifacts-filters/watchChannelApi'
import type { ArtifactWatchesApi } from './api'
import { EditChannelDialog, type ChannelEditOptions } from './EditChannelDialog'
import { deliveryLine, runLine } from './text'
import { LineText, SEND_TEST, useChannelTest } from './useChannelTest'

export interface ChannelListProps {
  api: ArtifactWatchesApi
  channels: WatchChannel[]
  agentNames: AgentNames
  agentsAvailable: boolean
  onChanged: () => void
  edit?: ChannelEditOptions
}

export function ChannelList({
  api,
  channels,
  agentNames,
  agentsAvailable,
  onChanged,
  edit,
}: ChannelListProps) {
  const [removing, setRemoving] = useState<WatchChannel | null>(null)
  const [editing, setEditing] = useState<WatchChannel | null>(null)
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
      toast.error(humanError(e))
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
                  onEdit={edit ? () => setEditing(channel) : undefined}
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
        body="Everything you follow through it stops too."
        confirmLabel="Remove"
        busyLabel="Removing…"
        busy={busy}
        onCancel={() => setRemoving(null)}
        onConfirm={() => void remove()}
      />
      {edit && editing && (
        <EditChannelDialog
          key={editing.id}
          api={api}
          channel={editing}
          options={edit}
          onClose={() => setEditing(null)}
          onSaved={onChanged}
        />
      )}
    </>
  )
}

interface ChannelRowProps {
  api: ArtifactWatchesApi
  channel: WatchChannel
  agentNames: AgentNames
  agentsAvailable: boolean
  onChanged: () => void
  onEdit?: () => void
  onRemove: () => void
}

function ChannelRow({
  api,
  channel,
  agentNames,
  agentsAvailable,
  onChanged,
  onEdit,
  onRemove,
}: ChannelRowProps) {
  const { testing, result, sendTest } = useChannelTest(api, channel.id)
  const active = channel.active !== false
  const delivery = deliveryLine(channel)
  const run = runLine(channel, agentsAvailable)

  const update = async (patch: { is_default?: boolean; active?: boolean }) => {
    try {
      await api.updateChannel(channel.id, patch)
      onChanged()
    } catch (e) {
      toast.error(humanError(e))
    }
  }

  const makeDefault = () => void update({ is_default: true })
  const toggle = () => void update({ active: !active })
  const action = onEdit ? (
    <OverflowMenu
      label={`Actions for ${channel.name}`}
      variant="invisible"
      items={[
        {
          label: SEND_TEST,
          disabled: testing,
          disabledReason: 'A test is on its way.',
          onSelect: () => void sendTest(),
        },
        { label: 'Edit', onSelect: onEdit },
        ...(channel.is_default ? [] : [{ label: 'Make default', onSelect: makeDefault }]),
        { label: active ? 'Pause' : 'Resume', onSelect: toggle },
        { label: 'Remove', danger: true, onSelect: onRemove },
      ]}
    />
  ) : (
    <RowActions
      actions={[
        { label: 'Test', disabled: testing, onClick: () => void sendTest() },
        ...(channel.is_default ? [] : [{ label: 'Make default', onClick: makeDefault }]),
        { label: active ? 'Pause' : 'Resume', onClick: toggle },
        { label: 'Remove', tone: 'danger', onClick: onRemove },
      ]}
    />
  )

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
              <span title="Follow on the artifacts list uses this one">Default</span>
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
      action={action}
    />
  )
}

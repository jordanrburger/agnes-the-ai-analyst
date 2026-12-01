import { Button, ButtonInline } from '@keboola/design'
import { useState } from 'react'
import {
  AppLink,
  ChatCard,
  ChatCardActions,
  ChatCardHead,
  ChatCardStage,
  ChatFold,
  CopyValue,
  StateView,
  StatusMark,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { pluralize } from '../../patterns/pluralize'
import { changeHeading, changeStatusBadge, type SettingsChangesClient } from './api'
import { ChangeRows } from './ChangeRows'
import { useSettingsChange } from './useChangeActions'

export function SettingsChangeCard({
  client,
  changeId,
  live = false,
}: {
  client: SettingsChangesClient
  changeId: string
  live?: boolean
}) {
  const { query, act, stale } = useSettingsChange(client, changeId, live)
  const row = query.data
  const [asked, setAsked] = useState(false)
  if (row?.status === 'pending' && !asked) setAsked(true)
  if (!row) {
    return (
      <ChatCard label="Settings change">
        {query.isError ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            This settings change could not be loaded.
          </p>
        ) : (
          <StateView state="loading" message="Loading settings change" />
        )}
      </ChatCard>
    )
  }
  const badge = changeStatusBadge(row)
  const revealed = act.data?.revealed ?? row.revealed ?? []
  const busy = act.isPending
  const pending = row.status === 'pending'
  const undoable = row.status === 'applied' && row.undoable !== false
  const agent = row.agent_name ?? 'Your agent'
  const count = row.changes.length
  const card = (
    <ChatCard label={changeHeading(row)} settled={row.status === 'withdrawn'}>
      <ChatCardHead
        mark={<AgentAvatar seed={row.agent_id} size={28} />}
        title={pending ? `${agent} needs your OK` : changeHeading(row)}
        sub={`Change ${pluralize(count, 'setting')}`}
        status={pending ? undefined : <StatusMark tone={badge.tone} label={badge.label} />}
      />
      {pending && row.reason && <p className="tw:m-0 tw:text-sm">{row.reason}</p>}
      <ChatCardStage>
        <ChangeRows rows={row.changes} />
      </ChatCardStage>
      {revealed.map((item) =>
        item.secret ? (
          <div key={item.label} className="tw:flex tw:flex-col tw:gap-1">
            <p className="tw:m-0 tw:text-sm">
              {item.label}: copy its address and secret now. The secret is shown once.
            </p>
            {item.url && <CopyValue label="Address" value={item.url} />}
            <CopyValue label="Secret" value={item.secret} secret />
          </div>
        ) : item.url ? (
          <AppLink key={item.label} href={item.url} className="tw:text-sm">
            {item.label}
          </AppLink>
        ) : (
          <p key={item.label} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {item.label}
          </p>
        ),
      )}
      {pending && stale && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Changed since this was proposed. Ask the agent again.
        </p>
      )}
      {pending && !stale && (
        <ChatCardActions>
          <Button
            type="button"
            size="small"
            variant="secondary"
            disabled={busy}
            onClick={() => act.mutate('decline')}
          >
            Decline
          </Button>
          <Button type="button" size="small" disabled={busy} onClick={() => act.mutate('confirm')}>
            {`Apply ${pluralize(count, 'change')}`}
          </Button>
        </ChatCardActions>
      )}
      {undoable && (
        <ChatCardActions>
          <ButtonInline
            color="link"
            disabled={busy}
            title="Put the earlier settings back."
            onClick={() => act.mutate('undo')}
          >
            Undo
          </ButtonInline>
        </ChatCardActions>
      )}
    </ChatCard>
  )
  const open =
    pending ||
    row.status === 'applying' ||
    row.status === 'failed' ||
    revealed.length > 0 ||
    (asked && row.status === 'applied')
  if (open) return card
  return (
    <ChatFold
      summary={
        <>
          <AgentAvatar seed={row.agent_id} size={18} />
          <span>{`${changeHeading(row)} · ${pluralize(count, 'setting')}`}</span>
        </>
      }
    >
      {card}
    </ChatFold>
  )
}

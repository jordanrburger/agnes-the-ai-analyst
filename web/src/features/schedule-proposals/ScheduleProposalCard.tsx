import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import {
  AppLink,
  ChatCard,
  ChatCardActions,
  ChatCardHead,
  ChatCardStage,
  ChatFold,
  dateTime,
  localTimeZone,
  StateView,
  StatusMark,
  Timestamp,
  WeekStrip,
  type WeekStripRow,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { useAppliedRefresh, useProposalActions } from './actions'
import {
  ACTIONS,
  actionOf,
  agentPath,
  agentSchedulesPath,
  proposalHeading,
  proposalStatusBadge,
  type ScheduleProposal,
  type ScheduleProposalsClient,
} from './api'
import { ProposalChanges, ProposalStateNote } from './changes'
import { weekRhythm } from './weekRhythm'

export function useScheduleProposal(client: ScheduleProposalsClient, id: string) {
  return useQuery({
    queryKey: ['schedule-proposals', id],
    queryFn: () => client.detail(id),
    retry: false,
  })
}

const foldSummary = (row: ScheduleProposal, outcome: string) => {
  const agent = row.agent_name ?? 'Your agent'
  return row.status === 'applied'
    ? `${agent} ${ACTIONS[actionOf(row)].done}`
    : `${agent}: proposal ${outcome.toLowerCase()}`
}

function Footer({ row }: { row: ScheduleProposal }) {
  if (row.status === 'pending' && !row.stale) {
    return (
      <>
        Expires <Timestamp value={row.expires_at} />
        {row.action === 'pause' || row.action === 'delete'
          ? ''
          : ' · runs on its own as you, with your access'}
      </>
    )
  }
  if (row.status === 'undone') {
    return row.action === 'create' ? null : (
      <AppLink href={agentSchedulesPath(row)}>Open the schedule</AppLink>
    )
  }
  if (row.status !== 'applied') return null
  return row.action === 'delete' ? (
    <AppLink href={agentPath(row)}>Open the agent’s runs</AppLink>
  ) : (
    <AppLink href={agentSchedulesPath(row)}>Open the schedule</AppLink>
  )
}

const zoneName = (zone: string) => (zone.split('/').pop() ?? zone).replaceAll('_', ' ')

const inZone = (time: string, zone: string) =>
  zone === localTimeZone() ? time : `${time} ${zoneName(zone)}`

function rhythmRows(row: ScheduleProposal): WeekStripRow[] | null {
  const action = actionOf(row)
  const now = row.before ? weekRhythm(row.before.schedule) : null
  const next = weekRhythm(row.after?.schedule ?? row.schedule)
  const nextZone = row.after?.timezone ?? row.timezone
  if (action === 'update') {
    if (!row.changed_fields.includes('schedule') || !now || !next || !row.before) return null
    return [
      { label: 'Now', ...now, time: inZone(now.time, row.before.timezone), was: true },
      { label: 'New', ...next, time: inZone(next.time, nextZone) },
    ]
  }
  if (action === 'create')
    return next ? [{ label: 'Runs', ...next, time: inZone(next.time, nextZone) }] : null
  return null
}

function rhythmSentence(row: ScheduleProposal): string {
  const terms = row.after ?? row.before
  const label = terms?.schedule_label ?? row.schedule_label ?? row.schedule
  const zone = terms?.timezone ?? row.timezone
  const first = row.next_runs[0]
  if (!first) return `${label}.`
  return `${label}. Next run ${dateTime(first)}${zone === localTimeZone() ? '' : ', your time'}.`
}

export function ScheduleProposalCard({
  client,
  proposalId,
  confirmUrl,
}: {
  client: ScheduleProposalsClient
  proposalId: string
  confirmUrl: string | null
}) {
  const query = useScheduleProposal(client, proposalId)
  const row = query.data
  const actions = useProposalActions(client, row, 'small')
  useAppliedRefresh(row)
  const [asked, setAsked] = useState(false)
  if (row?.status === 'pending' && !asked) setAsked(true)

  if (!row) {
    return (
      <ChatCard label="Schedule proposal">
        {query.isError ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            This schedule proposal could not be loaded.{' '}
            {confirmUrl && <AppLink href={confirmUrl}>Open the proposal</AppLink>}
          </p>
        ) : (
          <StateView state="loading" message="Loading schedule proposal" />
        )}
      </ChatCard>
    )
  }

  const badge = proposalStatusBadge(row)
  const rows = rhythmRows(row)
  const card = (
    <ChatCard label={`Schedule proposal ${row.name}`}>
      <ChatCardHead
        mark={<AgentAvatar seed={row.agent_id} size={28} />}
        title={proposalHeading(row)}
        sub={row.name}
        status={<StatusMark tone={badge.tone} label={badge.label} />}
      />
      {rows && (
        <ChatCardStage>
          <WeekStrip rows={rows} />
          <p className="tw:m-0 tw:text-sm">{rhythmSentence(row)}</p>
        </ChatCardStage>
      )}
      <ProposalChanges row={row} drawn={rows !== null} />
      <ProposalStateNote row={row} />
      <ChatCardActions note={<Footer row={row} />}>
        {actions.undoAction ?? (
          <>
            {actions.secondaryAction}
            {actions.primaryAction}
          </>
        )}
      </ChatCardActions>
    </ChatCard>
  )
  if (row.status === 'pending' || (asked && row.status === 'applied')) return card
  return (
    <ChatFold
      summary={
        <>
          <AgentAvatar seed={row.agent_id} size={18} />
          <span>{`${foldSummary(row, badge.label)} · ${row.name}`}</span>
        </>
      }
    >
      {card}
    </ChatFold>
  )
}

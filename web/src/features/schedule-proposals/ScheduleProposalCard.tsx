import { useQuery } from '@tanstack/react-query'
import { AppLink, StateView, StatusMark, Timestamp } from '../../patterns'
import { useProposalActions } from './actions'
import {
  ACTIONS,
  actionOf,
  agentPath,
  agentSchedulesPath,
  proposalStatusBadge,
  type ScheduleProposal,
  type ScheduleProposalsClient,
} from './api'
import { ProposalChanges, ProposalStateNote } from './changes'

export function useScheduleProposal(client: ScheduleProposalsClient, id: string) {
  return useQuery({
    queryKey: ['schedule-proposals', id],
    queryFn: () => client.detail(id),
    retry: false,
  })
}

function Footer({ row }: { row: ScheduleProposal }) {
  if (row.status === 'pending' && !row.stale) {
    return (
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Expires <Timestamp value={row.expires_at} />.
        {row.action === 'pause' || row.action === 'delete'
          ? ''
          : ' Runs on its own as you, with your access.'}
      </p>
    )
  }
  if (row.status !== 'applied') return null
  return (
    <p className="tw:m-0 tw:text-sm">
      {row.action === 'delete' ? (
        <AppLink href={agentPath(row)}>Open the agent’s runs</AppLink>
      ) : (
        <AppLink href={agentSchedulesPath(row)}>Open the schedule</AppLink>
      )}
    </p>
  )
}

function Frame({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <section
      aria-label={label}
      className="tw:flex tw:flex-col tw:gap-3 tw:border tw:border-border tw:bg-card tw:p-3"
      style={{ borderRadius: 'var(--ds-radius-card)' }}
    >
      {children}
    </section>
  )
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

  if (!row) {
    return (
      <Frame label="Schedule proposal">
        {query.isError ? (
          <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            This schedule proposal could not be loaded.{' '}
            {confirmUrl && <AppLink href={confirmUrl}>Open the proposal</AppLink>}
          </p>
        ) : (
          <StateView state="loading" message="Loading schedule proposal" />
        )}
      </Frame>
    )
  }

  const badge = proposalStatusBadge(row)
  return (
    <Frame label={`Schedule proposal ${row.name}`}>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
          <span className="tw:text-sm tw:text-muted-foreground">
            {row.agent_name ?? 'Your agent'} {ACTIONS[actionOf(row)].heading}
          </span>
          <span className="tw:font-semibold">{row.name}</span>
        </div>
        <StatusMark tone={badge.tone} label={badge.label} />
      </div>
      <ProposalChanges row={row} />
      <ProposalStateNote row={row} />
      <Footer row={row} />
      {actions.primaryAction && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          {actions.primaryAction}
          {actions.secondaryAction}
        </div>
      )}
    </Frame>
  )
}

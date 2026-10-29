import { ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { AppLink, dateTime, StateView, StatusMark, Timestamp } from '../../patterns'
import { useProposalActions } from './actions'
import {
  agentSchedulesPath,
  proposalStatusBadge,
  type ScheduleProposal,
  type ScheduleProposalsClient,
} from './api'

const PROMPT_PREVIEW_CHARS = 280

export function useScheduleProposal(client: ScheduleProposalsClient, id: string) {
  return useQuery({
    queryKey: ['schedule-proposals', id],
    queryFn: () => client.detail(id),
    retry: false,
  })
}

function PromptText({ prompt }: { prompt: string }) {
  const [open, setOpen] = useState(false)
  const long = prompt.length > PROMPT_PREVIEW_CHARS
  const shown = long && !open ? `${prompt.slice(0, PROMPT_PREVIEW_CHARS).trimEnd()}…` : prompt
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <p className="tw:m-0 tw:whitespace-pre-wrap tw:text-sm">{shown}</p>
      {long && (
        <ButtonInline onClick={() => setOpen((value) => !value)} aria-expanded={open}>
          {open ? 'Show less' : 'Show the full prompt'}
        </ButtonInline>
      )}
    </div>
  )
}

function Terms({ row }: { row: ScheduleProposal }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:text-sm">
        <span className="tw:font-semibold">{row.schedule_label ?? row.schedule}</span>
        <span className="tw:text-muted-foreground"> · {row.timezone}</span>
      </p>
      <PromptText prompt={row.prompt} />
      {row.next_runs.length > 0 && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Next runs (your time): {row.next_runs.map((at) => dateTime(at)).join(' · ')}
        </p>
      )}
      {row.status === 'pending' && (
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          Expires <Timestamp value={row.expires_at} />. Runs on its own as you, with your access.
        </p>
      )}
    </div>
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

  const badge = proposalStatusBadge(row.status)
  return (
    <Frame label={`Schedule proposal ${row.name}`}>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:justify-between tw:gap-2">
        <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-0.5">
          <span className="tw:text-sm tw:text-muted-foreground">
            {row.agent_name ?? 'Your agent'} proposes a schedule
          </span>
          <span className="tw:font-semibold">{row.name}</span>
        </div>
        <StatusMark tone={badge.tone} label={badge.label} />
      </div>
      <Terms row={row} />
      {actions.primaryAction && (
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          {actions.primaryAction}
          {actions.secondaryAction}
        </div>
      )}
      {row.status === 'created' && (
        <p className="tw:m-0 tw:text-sm">
          <AppLink href={agentSchedulesPath(row)}>Open the schedule</AppLink>
        </p>
      )}
    </Frame>
  )
}

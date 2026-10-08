import { Button, ButtonInline } from '@keboola/design'
import type { UseQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { Note, SidePanel } from '../../patterns'
import { History, Section, ShareLine, reachSummary } from '../admin-agents/AgentPanel'
import { firstName, type PendingActions } from '../admin-agents/PendingBlock'
import type { AgentShareHistory } from '../admin-agents/types'
import { STALE_CLASS } from './RequestList'
import {
  ageText,
  areaLine,
  askerName,
  audienceName,
  isStale,
  peopleCount,
  peopleIn,
  waitingMs,
  type ShareRequest,
} from './requests'

export interface RequestReviewProps {
  /** The request under review; the panel is closed when null. */
  item: ShareRequest | null
  /** The agent's other waiting requests. */
  others: ShareRequest[]
  history: UseQueryResult<AgentShareHistory>
  actions: PendingActions
  onSwitch: (item: ShareRequest) => void
  onClose: () => void
  /** Decision dialogs: rendered inside the panel so they stack above it. */
  dialogs: ReactNode
}

function Reach({ item }: { item: ShareRequest }) {
  const { row } = item
  const { reach } = row
  const areas = [
    ['Data', reach.tables_mode],
    ['Tools', reach.plugins_mode],
    ['Connections', reach.connections_mode],
    ['Memory', reach.memory_mode],
  ] as const
  return (
    <Section title="What it can reach">
      <div>{reachSummary(row)}</div>
      <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
        {areas.map(([label, mode]) => (
          <li key={label}>
            <span className="tw:font-medium">{label}</span>{' '}
            <span className="tw:text-muted-foreground">{areaLine(mode, row)}</span>
          </li>
        ))}
      </ul>
    </Section>
  )
}

/** The review of one share request: what the group would be able to use, then
    the decision in a footer that stays put. */
export function RequestReview({
  item,
  others,
  history,
  actions,
  onSwitch,
  onClose,
  dialogs,
}: RequestReviewProps) {
  const now = Date.now()
  const target = item ? audienceName(item.request) : ''
  const owner = item ? firstName(item.row.owner_name) : ''
  const who = item?.row.owner_name ? owner : 'The owner'
  return (
    <SidePanel
      open={item !== null}
      onOpenChange={(open) => !open && onClose()}
      title={
        item ? `Let ${item.request.is_everyone ? 'everyone' : target} use “${item.row.name}”?` : ''
      }
      subtitle={
        item
          ? [
              `Asked by ${askerName(item.row, item.request)}`,
              `waiting ${ageText(waitingMs(item.request, now))}`,
              peopleIn(item.request),
            ].join(' · ')
          : undefined
      }
      footer={
        item && (
          <div className="tw:flex tw:w-full tw:flex-wrap tw:items-center tw:justify-between tw:gap-3">
            <small className="tw:text-muted-foreground">
              {who} gets a notification either way.
            </small>
            <div className="tw:flex tw:flex-wrap tw:gap-2">
              <Button
                type="button"
                variant="outline"
                disabled={actions.busy}
                onClick={() => actions.onDecline(item.row, item.request)}
              >
                Decline…
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={actions.busy}
                onClick={() => actions.onApprove(item.row, item.request)}
              >
                {item.request.is_everyone ? 'Approve for everyone' : `Approve for ${target}`}
              </Button>
            </div>
          </div>
        )
      }
    >
      {item && (
        <div className="tw:flex tw:flex-col tw:gap-6 tw:py-4">
          <Note tone="neutral">
            {item.request.is_everyone ? 'Everyone on the instance' : `${target} members`} would use
            this agent with {item.row.owner_name ? `${owner}’s` : 'the owner’s'} access, limited to
            what’s below. Their own access doesn’t limit it.
          </Note>
          <Section title="Role">
            <div>{item.row.role || 'No role yet'}</div>
          </Section>
          <Reach item={item} />
          {others.length > 0 && (
            <Section title="Also waiting for this agent">
              <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
                {others.map((o) => {
                  const ms = waitingMs(o.request, now)
                  return (
                    <li key={o.request.request_id}>
                      <ButtonInline type="button" onClick={() => onSwitch(o)}>
                        {[audienceName(o.request), peopleCount(o.request)]
                          .filter(Boolean)
                          .join(' · ')}
                      </ButtonInline>{' '}
                      <small className={isStale(ms) ? STALE_CLASS : 'tw:text-muted-foreground'}>
                        waiting {ageText(ms)}
                      </small>
                    </li>
                  )
                })}
              </ul>
            </Section>
          )}
          <Section title="Who can use it">
            {!item.row.shares_known ? (
              <small>Could not be read.</small>
            ) : item.row.shares.length === 0 ? (
              <small>Only {owner} for now.</small>
            ) : (
              <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
                {item.row.shares.map((s) => (
                  <ShareLine key={`${s.group_id ?? s.group}`} share={s} />
                ))}
              </ul>
            )}
          </Section>
          <Section title="History">
            <History query={history} ownerName={owner} />
          </Section>
        </div>
      )}
      {dialogs}
    </SidePanel>
  )
}

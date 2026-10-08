import { Button, ButtonInline, Collapsible, Tooltip, TooltipProvider } from '@keboola/design'
import { Check, ChevronRight, History as HistoryIcon, UserX } from '@keboola/design/icons'
import type { UseQueryResult } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { KindTile, SidePanel, StateView } from '../../patterns'
import { History, ShareLine, reachSummary } from '../admin-agents/AgentPanel'
import { firstName, ownerLabel, type PendingActions } from '../admin-agents/PendingBlock'
import type { AgentShareHistory, SharePreview, SharePreviewItem } from '../admin-agents/types'
import { formatDay } from '../admin-agents/format'
import { ApprovalLines } from './ApprovalLines'
import { STALE_CLASS } from './RequestList'
import { ItemRow } from './ReviewItems'
import { SeverityPill } from './SeverityPill'
import {
  TIER2_SHOWN,
  agoText,
  alreadyTheirs,
  lowSentence,
  plural,
  summaryLines,
  tier2,
  uncheckedItems,
  type Severity,
} from './reviewModel'
import {
  ageText,
  askedByOwner,
  askerName,
  audienceName,
  isStale,
  ownerIsGone,
  peopleCount,
  waitingMs,
  type ShareRequest,
} from './requests'

export interface RequestReviewProps {
  /** The request under review; the panel is closed when null. */
  item: ShareRequest | null
  /** The agent's other waiting requests. */
  others: ShareRequest[]
  /** What the requested group would get; idle while nothing is open. */
  preview: UseQueryResult<SharePreview>
  history: UseQueryResult<AgentShareHistory>
  actions: PendingActions
  onSwitch: (item: ShareRequest) => void
  onClose: () => void
  /** Decision dialogs: rendered inside the panel so they stack above it. */
  dialogs: ReactNode
}

/** A plain line with a count and a chevron; it opens in place. No box, a hairline between. */
function Fold({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <Collapsible className="rd-fold">
      <Collapsible.Trigger className="rd-fold__trigger">
        <span>{title}</span>
        <span className="rd-fold__hint">
          {hint}
          <ChevronRight className="rd-fold__chev" aria-hidden />
        </span>
      </Collapsible.Trigger>
      <Collapsible.Content className="rd-fold__content">{children}</Collapsible.Content>
    </Collapsible>
  )
}

function Rows({ items, owner }: { items: SharePreviewItem[]; owner: string }) {
  return (
    <ul className="rd-rows">
      {items.map((i) => (
        <ItemRow key={`${i.type}:${i.id}`} item={i} owner={owner} />
      ))}
    </ul>
  )
}

/** What is new for the group, risky first, in one flat list: eight rows, then “Show all”. */
function NewList({
  preview,
  group,
  owner,
}: {
  preview: SharePreview
  group: string
  owner: string
}) {
  const t = tier2(preview, group)
  const [all, setAll] = useState(false)
  if (t.items.length === 0 && t.count === 0) return null
  const shown = all ? t.items : t.items.slice(0, TIER2_SHOWN)
  return (
    <section className="rd-sec" data-testid="review-new">
      <h4>
        {t.heading} <span>{t.count}</span>
      </h4>
      <Rows items={shown} owner={owner} />
      {!all && t.items.length > TIER2_SHOWN && (
        <ButtonInline
          type="button"
          variant="custom"
          color="custom"
          className="rd-showall"
          onClick={() => setAll(true)}
        >
          Show all {t.items.length}
        </ButtonInline>
      )}
      {all && t.unlisted > 0 && (
        <div className="rd-note">{plural(t.unlisted, 'more isn’t', 'more aren’t')} listed.</div>
      )}
    </section>
  )
}

/** The most recent decline with a reason, for any group: context before approving something an
    admin already turned down once. */
function PastDeclines({ history }: { history: UseQueryResult<AgentShareHistory> }) {
  const declined = (history.data?.events ?? [])
    .filter((e) => e.kind === 'declined' && e.note)
    .sort((a, b) => (b.at ?? '').localeCompare(a.at ?? ''))
  const [latest, ...rest] = declined
  if (!latest) return null
  const day = formatDay(latest.at)
  return (
    <div className="rd-prior">
      <HistoryIcon aria-hidden />
      <span>
        Declined for {latest.is_everyone ? 'everyone' : latest.group}
        {day ? ` on ${day}` : ''}: “{latest.note}”
        {rest.length > 0 ? ` and ${rest.length} more` : ''}
      </span>
    </div>
  )
}

/** The review of one share request. The eye goes severity, then “If you approve”, then what is
    new, then the rest; the decision stays in a footer. */
export function RequestReview({
  item,
  others,
  preview,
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
  const gone = item ? ownerIsGone(item.row) : false
  const data = preview.data
  const severity: Severity | null = gone
    ? 'blocked'
    : (data?.severity ?? item?.request.severity ?? null)
  const askedMs = item ? waitingMs(item.request, now) : 0
  const sharedWith = item?.row.shares ?? []
  const events = history.data?.events.length
  const byOwner = item ? askedByOwner(item.row, item.request) : true
  const high = severity === 'high'
  const everyone = item?.request.is_everyone ?? false

  let body: ReactNode = null
  if (item) {
    const lowBox =
      data && severity === 'low' ? (
        <div className="rd-ok" data-testid="review-ok">
          <Check aria-hidden />
          <div>
            <b>Nothing changes for {target}</b>
            <small>{lowSentence(data.summary)}</small>
          </div>
        </div>
      ) : null
    const blockBox = gone ? (
      <div className="rd-block" data-testid="review-blocked">
        <UserX aria-hidden />
        <div>
          <b>
            {item.row.owner_state === 'missing'
              ? 'The owner’s account is gone.'
              : `${ownerLabel(item.row)} is deactivated.`}
          </b>
          <small>
            The agent can’t answer anyone until someone takes it over. Decline it, or leave it
            waiting.
          </small>
        </div>
      </div>
    ) : null
    const theirs = data && !everyone ? alreadyTheirs(data) : []
    const unchecked = data ? uncheckedItems(data) : []
    const allMemory = unchecked.every((i) => i.type === 'memory_domain')
    body = (
      <>
        {blockBox ?? lowBox ?? <ApprovalLines lines={summaryLines(item, data)} people={item} />}
        {preview.isPending && !lowBox && (
          <div className="rd-wait">
            <StateView state="loading" message="Loading what it can use…" />
          </div>
        )}
        {preview.isError && (
          <div className="rd-note rd-note--pad">
            <div>{reachSummary(item.row)}</div>
            The details couldn’t be loaded, so this is the short version.
          </div>
        )}
        {data && !lowBox && <NewList preview={data} group={target} owner={owner} />}
        <div className="rd-t3">
          {theirs.length > 0 && (
            <Fold
              title="Already theirs"
              hint={String(data?.summary.new_access.has_count ?? theirs.length)}
            >
              <Rows items={theirs} owner={owner} />
            </Fold>
          )}
          {unchecked.length > 0 && (
            <Fold
              title="Can’t be checked"
              hint={
                allMemory ? `${unchecked.length} memory` : plural(unchecked.length, 'item', 'items')
              }
            >
              <Rows items={unchecked} owner={owner} />
            </Fold>
          )}
          {(!item.row.shares_known || sharedWith.length > 0) && (
            <Fold
              title="Who uses it now"
              hint={
                !item.row.shares_known ? 'Unknown' : plural(sharedWith.length, 'group', 'groups')
              }
            >
              {!item.row.shares_known ? (
                <small>Could not be read.</small>
              ) : (
                <ul className="rv-waiting">
                  {sharedWith.map((s) => (
                    <ShareLine key={`${s.group_id ?? s.group}`} share={s} />
                  ))}
                </ul>
              )}
            </Fold>
          )}
          {others.length > 0 && (
            <Fold
              title="Also waiting for this agent"
              hint={plural(others.length, 'group', 'groups')}
            >
              <ul className="rv-waiting">
                {others.map((o) => {
                  const ms = waitingMs(o.request, now)
                  return (
                    <li key={o.request.request_id}>
                      <Button
                        type="button"
                        variant="outline"
                        className="rv-wait"
                        onClick={() => onSwitch(o)}
                      >
                        <span className="rv-wait__who">
                          {[audienceName(o.request), peopleCount(o.request)]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                        <small className={isStale(ms) ? STALE_CLASS : 'rd-muted'}>
                          waiting {ageText(ms)}
                        </small>
                      </Button>
                    </li>
                  )
                })}
              </ul>
            </Fold>
          )}
          {events !== undefined && events > 0 && (
            <Fold title="History" hint={plural(events, 'event', 'events')}>
              <History query={history} ownerName={owner} />
            </Fold>
          )}
        </div>
        <PastDeclines history={history} />
        <div className="rd-meta">
          {[
            item.row.role ? item.row.role.replace(/[.\s]+$/, '') : 'No role yet',
            item.row.status === 'ready' ? 'Ready' : 'Draft',
            gone ? '' : `${who} is notified either way`,
          ]
            .filter(Boolean)
            .join('. ')}
          .
        </div>
      </>
    )
  }

  return (
    <SidePanel
      open={item !== null}
      onOpenChange={(open) => !open && onClose()}
      lockEscape={Boolean(dialogs)}
      flush
      lead={<KindTile kind="agent" size={40} />}
      leadEnd={severity ? <SeverityPill severity={severity} /> : undefined}
      title={item?.row.name ?? ''}
      subtitle={
        item && (
          <span className="rd-by">
            <b>{askerName(item.row, item.request)}</b>
            {byOwner ? '' : ' (not the owner)'} wants to share it with <b>{target}</b> ·{' '}
            {agoText(askedMs, ageText(askedMs))}
          </span>
        )
      }
      footer={
        item && (
          <TooltipProvider>
            <div className="rv-footer">
              <div className="rv-footer__buttons">
                <Button
                  type="button"
                  variant="outline"
                  disabled={actions.busy}
                  onClick={() => actions.onDecline(item.row, item.request)}
                >
                  Decline…
                </Button>
                {gone ? (
                  <Tooltip
                    tooltip="The owner is deactivated, so the agent can’t answer anyone."
                    triggerAsChild
                  >
                    <span className="rv-tip" tabIndex={0}>
                      <Button type="button" variant="primary" disabled>
                        Approve…
                      </Button>
                    </span>
                  </Tooltip>
                ) : (
                  <Button
                    type="button"
                    variant={high ? 'danger' : 'primary'}
                    disabled={actions.busy}
                    onClick={() => actions.onApprove(item.row, item.request, preview.data)}
                  >
                    {high && everyone ? 'Approve for everyone…' : 'Approve…'}
                  </Button>
                )}
              </div>
            </div>
          </TooltipProvider>
        )
      }
    >
      {item && (
        <TooltipProvider>
          <div className="rd">{body}</div>
        </TooltipProvider>
      )}
      {dialogs}
    </SidePanel>
  )
}

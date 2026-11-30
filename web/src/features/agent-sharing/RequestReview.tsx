import { Button, ButtonInline, Collapsible, TooltipProvider } from '@keboola/design'
import { Check, ChevronRight, History as HistoryIcon, UserX } from '@keboola/design/icons'
import type { UseQueryResult } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { SidePanel, StateView, StatusMark, Timestamp } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { History, ShareLine } from '../admin-agents/AgentPanel'
import type { adminAgentsApi } from '../admin-agents/api'
import {
  firstName,
  ownerLabel,
  requesterDeleted,
  type PendingActions,
} from '../admin-agents/PendingBlock'
import type {
  AgentShareEvent,
  AgentShareHistory,
  SharePreview,
  SharePreviewItem,
} from '../admin-agents/types'
import { useAgentInstructions } from './api'
import { ApprovalLines, ApprovalScope } from './ApprovalLines'
import { ItemRow } from './ReviewItems'
import { SeverityPill } from './SeverityPill'
import {
  GROUP_COLLAPSE_OVER,
  GROUP_SHOWN,
  alreadyTheirs,
  composition,
  groupItems,
  lowHeadline,
  lowSentence,
  memoryAreas,
  summaryLines,
  tier2,
  uncheckedItems,
  type Severity,
} from './reviewModel'
import {
  askedByOwner,
  askedText,
  askerName,
  audienceName,
  quotedAudience,
  isStale,
  ownerIsGone,
  peopleCount,
  waitingMs,
  type ShareRequest,
} from './requests'
import { pluralize } from '../../patterns/pluralize'

export interface RequestReviewProps {
  client: Client
  item: ShareRequest | null
  others: ShareRequest[]
  preview: UseQueryResult<SharePreview>
  fullPreview?: UseQueryResult<SharePreview>
  onShowAll?: () => void
  history: UseQueryResult<AgentShareHistory>
  actions: PendingActions
  onSwitch: (item: ShareRequest) => void
  onClose: () => void
  dialogs: ReactNode
  /** What the last decision did, shown as a strip at the top while the review moves on. */
  notice?: string | null
}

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

type Client = ReturnType<typeof adminAgentsApi>

function Instructions({ client, agentId }: { client: Client; agentId: string }) {
  const query = useAgentInstructions(client, agentId)
  if (query.isPending) return <StateView state="loading" message="Loading its instructions…" />
  if (query.isError) return <small>Its instructions couldn’t be loaded.</small>
  if (!query.data) return <small>It has no instructions yet.</small>
  return <p className="rd-note rd-note--fold tw:whitespace-pre-wrap">{query.data}</p>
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

function NewList({
  preview,
  full,
  onShowAll,
  group,
  owner,
}: {
  preview: SharePreview
  full?: UseQueryResult<SharePreview>
  onShowAll?: () => void
  group: string
  owner: string
}) {
  const [everything, setEverything] = useState(false)
  const [opened, setOpened] = useState<ReadonlySet<string>>(new Set())
  const t = tier2(full?.data ?? preview, group)
  if (t.items.length === 0 && t.count === 0) return null
  const groups = groupItems(t.items)
  const composed = t.unlisted > 0 ? null : composition(groups)
  const loadingAll = everything && full?.isFetching
  const showAll = () => {
    setEverything(true)
    if (full?.isError) void full.refetch()
    else onShowAll?.()
  }
  return (
    <section className="rd-sec" data-testid="review-new">
      <h4>
        {t.heading} <span>{t.countLabel}</span>
      </h4>
      {composed && <p className="rd-comp">{composed}</p>}
      {groups.map((g) => {
        const folded = !everything && !opened.has(g.key) && g.items.length > GROUP_COLLAPSE_OVER
        return (
          <div key={g.key} className="rd-grp" data-testid={`group-${g.key}`}>
            <h5 className="rd-grp__h">
              {g.label} {t.unlisted === 0 && <span>{g.items.length}</span>}
            </h5>
            <Rows items={folded ? g.items.slice(0, GROUP_SHOWN) : g.items} owner={owner} />
            {folded && t.unlisted === 0 && (
              <ButtonInline
                type="button"
                variant="custom"
                color="custom"
                className="rd-showall"
                onClick={() => setOpened(new Set([...opened, g.key]))}
              >
                Show {g.items.length - GROUP_SHOWN} more {g.many}
              </ButtonInline>
            )}
          </div>
        )
      })}
      {t.unlisted > 0 && (
        <ButtonInline
          type="button"
          variant="custom"
          color="custom"
          className="rd-showall"
          disabled={loadingAll}
          onClick={showAll}
        >
          {loadingAll ? `Loading all ${t.count}…` : `Show all ${t.count}`}
        </ButtonInline>
      )}
      {full?.isError && !full.isFetching && (
        <div className="rd-note">The full list couldn’t be loaded.</div>
      )}
    </section>
  )
}

function PastDeclines({ history }: { history: UseQueryResult<AgentShareHistory> }) {
  const declined = (history.data?.events ?? [])
    .filter((e) => e.kind === 'declined' && e.note)
    .sort((a, b) => (b.at ?? '').localeCompare(a.at ?? ''))
  const [latest, ...rest] = declined
  if (!latest) return null
  return (
    <div className="rd-prior">
      <HistoryIcon aria-hidden />
      <span>
        Declined for {latest.is_everyone ? 'everyone' : latest.group}
        {latest.at ? (
          <>
            {' · '}
            <Timestamp value={latest.at} />
          </>
        ) : null}
        : “{latest.note}”{rest.length > 0 ? ` and ${rest.length} more` : ''}
      </span>
    </div>
  )
}

function historyView(
  events: readonly AgentShareEvent[] | undefined,
  current: ShareRequest,
  others: readonly ShareRequest[],
) {
  const otherIds = new Set(others.map((o) => o.request.request_id))
  const isOther = (e: AgentShareEvent) => e.pending && !!e.request_id && otherIds.has(e.request_id)
  const isCurrent = (e: AgentShareEvent) =>
    e.pending &&
    (e.request_id
      ? e.request_id === current.request.request_id
      : e.group === current.request.group && e.is_everyone === current.request.is_everyone)
  const kept = (events ?? []).filter((e) => !isOther(e))
  const onlyCurrent = kept.every(isCurrent)
  return { exclude: isOther, count: kept.length, hidden: kept.length === 0 || onlyCurrent }
}

export function RequestReview({
  client,
  item,
  others,
  preview,
  fullPreview,
  onShowAll,
  history,
  actions,
  onSwitch,
  onClose,
  dialogs,
  notice,
}: RequestReviewProps) {
  const now = Date.now()
  const target = item ? audienceName(item.request) : ''
  const owner = item ? firstName(item.row.owner_name) : ''
  const who = item?.row.owner_name ? owner : 'The owner'
  const gone = item ? ownerIsGone(item.row) : false
  const data = preview.data
  const listData = fullPreview?.data ?? data
  const unverified = !gone && (preview.isError || data?.severity === 'blocked')
  const severity: Severity | null = gone
    ? 'blocked'
    : (data?.severity ?? item?.request.severity ?? null)
  const sharedWith = item?.row.shares ?? []
  const byOwner = item ? askedByOwner(item.row, item.request) : true
  const high = severity === 'high'
  const everyone = item?.request.is_everyone ?? false
  const role = item?.row.role?.trim() ?? ''

  let body: ReactNode = null
  if (item) {
    const lowBox =
      data && severity === 'low' ? (
        <div className="rd-ok" data-testid="review-ok">
          <Check aria-hidden />
          <div>
            <b>{lowHeadline(data.summary, target)}</b>
            <small>{lowSentence(data.summary, owner)}</small>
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
          <small>The agent can’t answer anyone until someone takes it over. Decline it.</small>
        </div>
      </div>
    ) : unverified ? (
      <div className="rd-block" data-testid="review-unverified">
        <UserX aria-hidden />
        <div>
          <b>Couldn’t check what this agent can reach.</b>
          <small>Try again in a moment. It can’t be approved until it has been checked.</small>
        </div>
      </div>
    ) : null
    const theirs = listData && !everyone ? alreadyTheirs(listData) : []
    const unchecked = listData ? uncheckedItems(listData) : []
    const allMemory = unchecked.every((i) => i.type === 'memory_domain')
    const past = historyView(history.data?.events, item, others)
    body = (
      <>
        {blockBox ?? lowBox ?? (
          <ApprovalLines lines={summaryLines(item, data)} people={item} client={client} />
        )}
        {!gone && !unverified && <ApprovalScope owner={owner} />}
        {preview.isPending && !lowBox && !gone && (
          <div className="rd-wait">
            <StateView state="loading" message="Loading what it can use…" />
          </div>
        )}
        {data && !lowBox && !gone && !unverified && (
          <NewList
            key={item.request.request_id}
            preview={data}
            full={fullPreview}
            onShowAll={onShowAll}
            group={target}
            owner={owner}
          />
        )}
        <div className="rd-t3">
          <Fold title="What it does" hint="Instructions">
            <Instructions client={client} agentId={item.row.id} />
          </Fold>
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
              title={`Not verified · ${allMemory ? memoryAreas(unchecked.length) : pluralize(unchecked.length, 'item', 'items')}`}
            >
              <p className="rd-note rd-note--fold">
                We can’t tell whether {target} already has these.
              </p>
              <Rows items={unchecked} owner={owner} />
            </Fold>
          )}
          {(!item.row.shares_known || sharedWith.length > 0) && (
            <Fold
              title="Who uses it now"
              hint={
                !item.row.shares_known ? 'Unknown' : pluralize(sharedWith.length, 'group', 'groups')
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
              hint={pluralize(others.length, 'group', 'groups')}
            >
              <ul className="rv-waiting">
                {others.map((o) => {
                  const ms = waitingMs(o.request, now)
                  return (
                    <li key={o.request.request_id}>
                      <Button
                        type="button"
                        variant="secondary"
                        className="rv-wait"
                        onClick={() => onSwitch(o)}
                      >
                        <span className="rv-wait__who">
                          {[audienceName(o.request), peopleCount(o.request, o.row.owner_name)]
                            .filter(Boolean)
                            .join(' · ')}
                        </span>
                        {isStale(ms) ? (
                          <small>
                            <StatusMark
                              tone="needs-you"
                              label={`asked ${askedText(o.request, now)}`}
                            />
                          </small>
                        ) : (
                          <small className="rd-muted">asked {askedText(o.request, now)}</small>
                        )}
                      </Button>
                    </li>
                  )
                })}
              </ul>
            </Fold>
          )}
          {!past.hidden && (
            <Fold title="History" hint={pluralize(past.count, 'event', 'events')}>
              <History query={history} ownerName={owner} exclude={past.exclude} />
            </Fold>
          )}
        </div>
        <PastDeclines history={history} />
      </>
    )
  }

  return (
    <SidePanel
      open={item !== null}
      onOpenChange={(open) => !open && onClose()}
      lockEscape={Boolean(dialogs)}
      flush
      lead={item ? <AgentAvatar seed={item.row.id} size={40} /> : undefined}
      title={item?.row.name ?? ''}
      subtitle={
        item && (
          <>
            <span className="rd-by">
              {severity && <SeverityPill severity={severity} inline />}
              {severity && ' · '}
              <b>{askerName(item.row, item.request)}</b>
              {byOwner ? '' : ' (not the owner)'} wants to share it with{' '}
              <b>{quotedAudience(item.request)}</b>
              {'\u00a0·\u00a0'}
              <span className="rd-by__age">{askedText(item.request, now)}</span>
            </span>
            {role && (
              <p className="rd-role" title={role}>
                {role}
              </p>
            )}
          </>
        )
      }
      footer={
        item && (
          <div className="rv-footer">
            {!gone && !requesterDeleted(item.row, item.request) && (
              <span className="rv-footer__note">{who} is notified either way.</span>
            )}
            <div className="rv-footer__buttons">
              <Button
                type="button"
                variant={gone ? 'primary' : 'secondary'}
                disabled={actions.busy}
                onClick={() => actions.onDecline(item.row, item.request)}
              >
                Decline…
              </Button>
              {!gone && !unverified && (
                <Button
                  type="button"
                  variant="primary"
                  disabled={actions.busy}
                  onClick={() => actions.onApprove(item.row, item.request, preview.data)}
                >
                  {high && everyone ? 'Approve for everyone…' : 'Approve…'}
                </Button>
              )}
            </div>
          </div>
        )
      }
    >
      {item && (
        <TooltipProvider>
          <div className="rd" data-sev={severity ?? undefined}>
            {notice && (
              <p className="rd-notice" role="status" data-testid="review-notice">
                <Check aria-hidden /> <span>{notice}</span>
              </p>
            )}
            {body}
          </div>
        </TooltipProvider>
      )}
      {dialogs}
    </SidePanel>
  )
}

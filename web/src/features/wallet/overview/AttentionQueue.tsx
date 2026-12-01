import { AppLink } from '../../../patterns/AppLink'
import { Badge, Button, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useMemo, useState } from 'react'
import { ConfirmAction, Note } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import { noticesKeys } from '../api/notices'
import { overviewApi, overviewKeys, type NoticeItem, type WalletOverview } from '../api/overview'
import { explainAttentionPrompt } from '../assist/askAgent'
import { AskAgentLink } from '../assist/AskAgentLink'
import { noticeKindText, RELATED_TEXT, SEVERITY_TEXT } from '../notices/kinds'
import { MessageText } from '../notices/MessageText'
import { isWalletHref } from '../shell/network'
import { liveConditions, type LiveCondition } from '../shell/WalletBanners'
import { useWalletApi } from '../shell/useWalletOverview'
import { PersonName, utcText } from '../ui'

const NOTE_MAX = 1000
const MUTED = { color: 'var(--ds-text-secondary)' }

const SEVERITY_COLOR = {
  urgent: 'orange-inverse',
  warning: 'amber-inverse',
  info: 'gray-inverse',
} as const

const STATUS_TEXT: Record<NoticeItem['status'], string> = {
  open: 'Open',
  acknowledged: 'Acknowledged',
  resolved: 'Resolved',
}

interface Group {
  key: string
  live: LiveCondition | null
  notices: NoticeItem[]
}

export function attentionGroups(overview: WalletOverview): Group[] {
  const notices = overview.action_items.filter(
    (item): item is NoticeItem => item.source === 'notice' && item.status !== 'resolved',
  )
  const live = liveConditions(overview)
  const claimed = new Set<string>()
  const groups: Group[] = live.map((condition) => {
    const own = notices.filter((n) => n.incident_key === condition.incident_key)
    own.forEach((n) => claimed.add(n.key))
    return { key: condition.key, live: condition, notices: own }
  })
  for (const notice of notices)
    if (!claimed.has(notice.key)) groups.push({ key: notice.key, live: null, notices: [notice] })
  return groups
}

function timeText(at: string | null): string {
  return (at && utcText(at)) || 'a time that was not recorded'
}

const REVIEW_NOTE = 'Reviewed'

function isActivity(notice: NoticeItem): boolean {
  return notice.workflow === 'activity'
}

interface NoticeActions {
  canManage: boolean
  canControl: boolean
  network: string | null
  canChat: boolean
  busy: boolean
  onAcknowledge: (notice: NoticeItem) => void
  onResolve: (notice: NoticeItem) => void
  onReview: (notice: NoticeItem) => void
}

function ResolvedBy({ notice }: { notice: NoticeItem }) {
  return (
    <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-1 tw:text-sm">
      {notice.resolved_automatically ? 'Resolved by' : 'Reviewed by'}
      <PersonName person={notice.resolved_by} automatic={notice.resolved_automatically} />
      <span>{`on ${timeText(notice.resolved_at)}`}</span>
    </span>
  )
}

function merchantBlockHref(notice: NoticeItem): string | null {
  const related = notice.related
  return related && related.type === 'merchant' && isWalletHref(related.href) ? related.href : null
}

function MerchantReview({ notice, actions }: { notice: NoticeItem; actions: NoticeActions }) {
  const blockHref = merchantBlockHref(notice)
  return (
    <>
      {actions.canManage && notice.status !== 'resolved' && (
        <Button
          type="button"
          size="small"
          variant="secondary"
          disabled={actions.busy}
          onClick={() => actions.onReview(notice)}
        >
          Mark reviewed
        </Button>
      )}
      {actions.canControl && blockHref && (
        <AppLink href={blockHref} className="tw:text-sm">
          Block future purchases
        </AppLink>
      )}
    </>
  )
}

function NoticeRow({ notice, actions }: { notice: NoticeItem; actions: NoticeActions }) {
  const kind = noticeKindText(notice.kind, notice.title)
  const related = notice.related
  return (
    <li aria-label={kind.label} className="tw:flex tw:flex-col tw:gap-1">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Badge color={SEVERITY_COLOR[notice.severity]}>{SEVERITY_TEXT[notice.severity]}</Badge>
        <strong>{kind.label}</strong>
        <span className="tw:text-sm" style={MUTED}>
          {`Notice, ${STATUS_TEXT[notice.status].toLowerCase()}, raised ${timeText(notice.created_at)}`}
        </span>
      </div>
      <span className="tw:text-sm">
        {notice.message ? (
          <MessageText text={notice.message} network={actions.network} />
        ) : (
          kind.description
        )}
      </span>
      {notice.status === 'resolved' && <ResolvedBy notice={notice} />}
      {notice.status === 'acknowledged' && (
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-1 tw:text-sm">
          Acknowledged by <PersonName person={notice.acknowledged_by} />
          <span>{`on ${timeText(notice.acknowledged_at)}`}</span>
        </span>
      )}
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {related && isWalletHref(related.href) && (
          <AppLink href={related.href} className="tw:text-sm">
            {`${RELATED_TEXT[related.type] ?? 'Related record'} ${related.id}`}
          </AppLink>
        )}
        {notice.kind === 'merchant.new' && <MerchantReview notice={notice} actions={actions} />}
        {actions.canManage && !isActivity(notice) && notice.status === 'open' && (
          <Button
            type="button"
            size="small"
            variant="secondary"
            disabled={actions.busy}
            onClick={() => actions.onAcknowledge(notice)}
          >
            Acknowledge
          </Button>
        )}
        {actions.canManage && !isActivity(notice) && (
          <Button
            type="button"
            size="small"
            variant="secondary"
            disabled={actions.busy}
            onClick={() => actions.onResolve(notice)}
          >
            Resolve
          </Button>
        )}
        <AskAgentLink
          prompt={explainAttentionPrompt(notice)}
          label="Explain this"
          canChat={actions.canChat}
          size="small"
        />
      </div>
    </li>
  )
}

function LiveRow({
  condition,
  notices,
  actions,
}: {
  condition: LiveCondition
  notices: NoticeItem[]
  actions: NoticeActions
}) {
  return (
    <li aria-label={condition.title} className="tw:flex tw:flex-col tw:gap-1">
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Badge color={SEVERITY_COLOR[condition.severity]}>
          {SEVERITY_TEXT[condition.severity]}
        </Badge>
        <strong>{condition.title}</strong>
        <span className="tw:text-sm" style={MUTED}>
          {condition.since
            ? `Ongoing since ${timeText(condition.since)}`
            : 'Ongoing, start not recorded'}
        </span>
      </div>
      <span className="tw:text-sm">{condition.detail}</span>
      <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {isWalletHref(condition.action_href) && (
          <AppLink href={condition.action_href} className="tw:text-sm">
            {condition.action_label}
          </AppLink>
        )}
        <AskAgentLink
          prompt={explainAttentionPrompt(condition)}
          label="Explain this"
          canChat={actions.canChat}
          size="small"
        />
      </div>
      {notices.length > 0 && (
        <ul
          aria-label={`Notices about ${condition.title}`}
          className="tw:m-0 tw:mt-2 tw:flex tw:flex-col tw:gap-3 tw:pl-4"
          style={{ borderLeft: '2px solid var(--ds-border)' }}
        >
          {notices.map((n) => (
            <NoticeRow key={n.key} notice={n} actions={actions} />
          ))}
        </ul>
      )}
    </li>
  )
}

function ResolveDialog({
  notice,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  notice: NoticeItem
  busy: boolean
  error: string | null
  onCancel: () => void
  onConfirm: (note: string) => void
}) {
  const id = useId()
  const [note, setNote] = useState('')
  const trimmed = note.trim()
  const tooLong = trimmed.length > NOTE_MAX
  return (
    <ConfirmAction
      open
      title="Resolve notice"
      body={`${noticeKindText(notice.kind, notice.title).label}. Resolving removes this notice from the queue; a condition that is still going on stays.`}
      confirmLabel="Resolve notice"
      busyLabel="Resolving…"
      busy={busy}
      confirmDisabled={trimmed.length === 0 || tooLong}
      tone="primary"
      onCancel={onCancel}
      onConfirm={() => onConfirm(trimmed)}
    >
      <div className="tw:flex tw:flex-col tw:gap-1">
        <label htmlFor={id}>What was done (required)</label>
        <Textarea
          id={id}
          value={note}
          onValueChange={setNote}
          minRows={2}
          state={tooLong ? 'error' : 'default'}
          aria-invalid={tooLong}
          aria-required
        />
        {tooLong && <span role="alert">{`The note is longer than ${NOTE_MAX} characters.`}</span>}
        {error && <span role="alert">{error}</span>}
      </div>
    </ConfirmAction>
  )
}

export interface AttentionQueueProps {
  overview: WalletOverview
  canChat: boolean
}

function useNoticeActions(overview: WalletOverview, canChat: boolean) {
  const api = useWalletApi()
  const client = useMemo(() => overviewApi(api), [api])
  const queryClient = useQueryClient()
  const [resolving, setResolving] = useState<NoticeItem | null>(null)
  const [error, setError] = useState<string | null>(null)
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: overviewKeys.all, exact: true }),
      queryClient.invalidateQueries({ queryKey: noticesKeys.all }),
    ])
  const acknowledge = useMutation({
    mutationFn: (notice: NoticeItem) => client.acknowledge(notice.notice_id),
    meta: { success: { inPlace: true } },
    onMutate: () => setError(null),
    onSettled: refresh,
    onError: (e: Error) => setError(e.message),
  })
  const resolve = useMutation({
    meta: { success: 'Notice resolved.' },
    mutationFn: ({ notice, note }: { notice: NoticeItem; note: string }) =>
      client.resolve(notice.notice_id, note),
    onSuccess: () => setResolving(null),
    onSettled: refresh,
    onError: (e: Error) => setError(e.message),
  })
  const actions: NoticeActions = {
    canManage: overview.can_manage_notices,
    canControl: overview.can_control,
    network: overview.network,
    canChat,
    busy: acknowledge.isPending || resolve.isPending,
    onAcknowledge: (notice) => acknowledge.mutate(notice),
    onResolve: (notice) => {
      setError(null)
      resolve.reset()
      setResolving(notice)
    },
    onReview: (notice) => resolve.mutate({ notice, note: REVIEW_NOTE }),
  }
  return { actions, resolving, setResolving, resolve, error }
}

function TruncationNote({ shown, href, label }: { shown: number; href: string; label: string }) {
  return (
    <Note tone="warn" action={{ label, href }}>
      {`Showing the latest ${shown}. Older items are on the Notices page.`}
    </Note>
  )
}

export function AttentionQueue({ overview, canChat }: AttentionQueueProps) {
  const { actions, resolving, setResolving, resolve, error } = useNoticeActions(overview, canChat)
  const groups = attentionGroups(overview)
  return (
    <SectionCard id="wallet-attention" title="Needs action">
      <section aria-label="Needs action" className="tw:flex tw:flex-col tw:gap-3">
        {error && !resolving && <span role="alert">{error}</span>}
        {groups.length === 0 ? (
          <p className="tw:m-0" style={MUTED}>
            Nothing needs action.
          </p>
        ) : (
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-4 tw:p-0">
            {groups.map((group) =>
              group.live ? (
                <LiveRow
                  key={group.key}
                  condition={group.live}
                  notices={group.notices}
                  actions={actions}
                />
              ) : (
                group.notices.map((n) => <NoticeRow key={n.key} notice={n} actions={actions} />)
              ),
            )}
          </ul>
        )}
        {overview.action_truncated && (
          <TruncationNote
            shown={overview.action_items.length}
            href="/wallet/notices?status=unresolved"
            label="View unresolved notices"
          />
        )}
        <AppLink href="/wallet/notices" className="tw:text-sm">
          All notices
        </AppLink>
        {resolving && (
          <ResolveDialog
            notice={resolving}
            busy={resolve.isPending}
            error={error}
            onCancel={() => setResolving(null)}
            onConfirm={(note) => resolve.mutate({ notice: resolving, note })}
          />
        )}
      </section>
    </SectionCard>
  )
}

export function RecentActivity({ overview, canChat }: AttentionQueueProps) {
  const { actions, error } = useNoticeActions(overview, canChat)
  const items = overview.activity_items
  return (
    <SectionCard id="wallet-activity" title="Recent activity">
      <section aria-label="Recent activity" className="tw:flex tw:flex-col tw:gap-3">
        {error && <span role="alert">{error}</span>}
        {items.length === 0 ? (
          <p className="tw:m-0" style={MUTED}>
            No recent activity.
          </p>
        ) : (
          <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-3 tw:p-0">
            {items.map((n) => (
              <NoticeRow key={n.key} notice={n} actions={actions} />
            ))}
          </ul>
        )}
        {overview.activity_truncated && (
          <TruncationNote shown={items.length} href="/wallet/notices" label="View all notices" />
        )}
      </section>
    </SectionCard>
  )
}

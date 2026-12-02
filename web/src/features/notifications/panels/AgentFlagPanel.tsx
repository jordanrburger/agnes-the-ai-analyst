import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError, unwrap } from '../../../api/errors'
import { noteHandled } from '../../../handledNote'
import {
  AppLink,
  FactList,
  StateView,
  StatusMark,
  formatTimestamp,
  relativeAgo,
  type Fact,
} from '../../../patterns'
import { TEXT_LINK } from '../../../patterns/textLink'
import type { NotificationItem } from '../api'
import { PageLink } from '../PageLink'
import { isHandled } from '../state'
import { LeaveGuard } from '../../../patterns/leaveGuard'
import { TellSomeone } from '../../dashboard/TellSomeone'
import { chaseMessage, ownerOf, useAppProgress } from '../../dashboard/useAppProgress'
import { FlagTag } from './FlagTag'
import {
  amountText,
  askHref,
  flagAction,
  firstSentence,
  flagDocuments,
  flagPage,
  flagSeverity,
  monthLabel,
  reportName,
  type AgentFlag,
} from './agentFlagModel'
import { Unavailable } from './Unavailable'
import { AGENT_FLAG_QUERY_KEY, OPEN_AGENT_FLAGS_QUERY_KEY, useAgentFlag } from './useAgentFlag'

export interface AgentFlagPanelProps {
  api: ApiClient
  item: NotificationItem
  flagId: string
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

const KIND_LABEL: Record<string, string> = { finding: 'Finding', action: 'Action for you' }

/** Flags dismissed in this tab, so Undo survives the pane re-mounting while the row moves to Updates. */
const dismissedHere = new Set<string>()

export const DISMISS_REASONS = [
  'Being fixed at the source',
  'Not a problem',
  'Expected, already explained',
] as const
const OTHER = 'Other'

function shortDate(at: string | null | undefined): string {
  return at ? formatTimestamp(at, { mode: 'absolute', dateOnly: true }) : ''
}

export function DismissForm({
  busy,
  onDismiss,
  onCancel,
}: {
  busy: boolean
  onDismiss: (reason: string) => void
  onCancel: () => void
}) {
  const [choice, setChoice] = useState<string>('')
  const [other, setOther] = useState('')
  const reason = choice === OTHER ? other.trim() : choice
  return (
    <>
      {/* A reason typed under Other isn't lost by leaving the page by accident. */}
      <LeaveGuard dirty={other.trim().length > 0} />
      <form
        onKeyDown={(event) => {
          // Escape backs out of the reasons, like Cancel, and keeps focus where it was.
          if (event.key === 'Escape') {
            event.stopPropagation()
            onCancel()
          }
        }}
        className="tw:flex tw:flex-col tw:gap-2"
        style={{ width: '100%', maxWidth: 420, textAlign: 'left' }}
        onSubmit={(event) => {
          event.preventDefault()
          if (reason) onDismiss(reason)
        }}
      >
        <fieldset
          className="tw:flex tw:flex-col tw:gap-2"
          style={{ border: 0, margin: 0, padding: 0 }}
        >
          <legend style={{ fontWeight: 600, marginBottom: 6 }}>Why can it be set aside?</legend>
          {[...DISMISS_REASONS, OTHER].map((option, index) => (
            <label key={option} className="tw:flex tw:items-center tw:gap-2">
              <input
                autoFocus={index === 0}
                type="radio"
                name="dismiss-reason"
                value={option}
                checked={choice === option}
                onChange={() => setChoice(option)}
              />
              {option === OTHER ? 'Other…' : option}
            </label>
          ))}
          {choice === OTHER ? (
            <input
              aria-label="Your reason"
              placeholder="In one line"
              maxLength={200}
              value={other}
              onChange={(event) => setOther(event.target.value)}
              autoFocus
              style={{ padding: '6px 10px', borderRadius: 8, border: '1px solid var(--ds-border)' }}
            />
          ) : null}
        </fieldset>
        <p className="tw:m-0" style={{ fontSize: 13, color: 'var(--ds-text-secondary)' }}>
          The agent sees your reason. It stays dismissed until what the agent reports changes.
        </p>
        <div className="tw:flex tw:gap-2">
          <Button
            size="small"
            type="submit"
            disabled={busy}
            disabledReason={reason ? undefined : 'Pick a reason first'}
          >
            Dismiss
          </Button>
          <Button size="small" variant="secondary" type="button" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
        </div>
      </form>
    </>
  )
}

function facts(flag: AgentFlag): Fact[] {
  const out: Fact[] = []
  const company = flag.entity_label ?? flag.entity
  if (company) out.push({ label: 'Company', value: company })
  const documents = flagDocuments(flag)
  const amounts = flag.amounts ?? []
  if (documents.length)
    out.push({
      label: documents.length > 1 ? 'Documents' : 'Document',
      value: documents.join(', '),
    })
  if (amounts.length)
    out.push({
      label: amounts.length > 1 ? 'Amounts' : 'Amount',
      value: amounts
        .map((amount) =>
          amount.document && documents.length > 1
            ? `${amountText(amount)} (${amount.document})`
            : amountText(amount),
        )
        .join(', '),
    })
  const report = reportName(flag)
  if (report || flag.line)
    out.push({ label: 'Where', value: [report, flag.line].filter(Boolean).join(' › ') })
  const month = monthLabel(flag.period)
  if (month) out.push({ label: 'Month', value: month })
  // Sent to a group, the group says who else sees it; to one person it's you, so it says nothing.
  if (flag.to.type === 'group' && flag.to.name)
    out.push({ label: 'For the group', value: flag.to.name })
  return out
}

export function AgentFlagPanel({
  api,
  item,
  flagId,
  now,
  onOpenPage,
  onMarkRead,
}: AgentFlagPanelProps) {
  const state = useAgentFlag(api, flagId)
  const page = state.data ? flagPage(state.data) : null
  // Only a flag about a whole report (no statement line) has an owner in the app's progress.
  const progress = useAppProgress(
    api,
    page?.slug,
    state.data && !state.data.line ? state.data.report : null,
    state.data?.period,
  ).data
  const owner = ownerOf(progress, state.data?.entity)
  const [chasing, setChasing] = useState(false)
  const queryClient = useQueryClient()
  const [asking, setAsking] = useState(false)
  const dismissButton = useRef<HTMLButtonElement>(null)
  const wasAsking = useRef(false)
  useEffect(() => {
    if (wasAsking.current && !asking) dismissButton.current?.focus()
    wasAsking.current = asking
  }, [asking])
  const [undoable, setUndoable] = useState(() => dismissedHere.has(flagId))
  const refresh = async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: AGENT_FLAG_QUERY_KEY(flagId) }),
      queryClient.invalidateQueries({ queryKey: OPEN_AGENT_FLAGS_QUERY_KEY }),
      queryClient.invalidateQueries({ queryKey: ['notifications'] }),
    ])
  }
  const dismiss = useMutation({
    // The pane shows the flag as dismissed, and a note with Undo confirms it.
    meta: { success: { inPlace: true } },
    mutationFn: (reason: string) =>
      unwrap(
        api.POST('/api/v1/agent-flags/{flag_id}/dismiss', {
          params: { path: { flag_id: flagId } },
          body: { reason },
        }),
      ),
    onSuccess: async (_flag, reason) => {
      setAsking(false)
      dismissedHere.add(flagId)
      setUndoable(true)
      noteHandled(`Dismissed: ${reason}`, {
        label: 'Undo',
        onClick: () => {
          void unwrap(
            api.POST('/api/v1/agent-flags/{flag_id}/undo-dismiss', {
              params: { path: { flag_id: flagId } },
            }),
          ).then(() => {
            dismissedHere.delete(flagId)
            return refresh()
          })
        },
      })
      await refresh()
    },
  })
  const undo = useMutation({
    meta: { success: { inPlace: true } },
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/agent-flags/{flag_id}/undo-dismiss', {
          params: { path: { flag_id: flagId } },
        }),
      ),
    onSuccess: async () => {
      dismissedHere.delete(flagId)
      setUndoable(false)
      await refresh()
    },
  })
  if (state.isPending) return <StateView state="loading" message="Loading the flag…" />
  if (state.isError) {
    const status = state.error instanceof ApiError ? state.error.status : 0
    if (status === 403 || status === 404) return <Unavailable />
    return (
      <StateView
        state="failed"
        message="The flag couldn't be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void state.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }

  const flag = state.data
  const handled = isHandled(item) || flag.state === 'resolved'
  const shown = [...facts(flag), ...(owner ? [{ label: 'Owner', value: owner.name }] : [])]
  const primary = flagAction(flag)
  const askLink = handled ? null : askHref(flag)
  // The company is in the pane's title; the line says who found it and when.
  const byline = [flag.agent.name, flag.check].filter(Boolean).join(' · ')
  const dismissedBy = flag.state === 'resolved' && flag.resolved_by?.type === 'person'
  const mayUndo = dismissedBy && (undoable || Boolean(flag.dismissed_by_you))
  // A decision waiting on a person is made where the agent's action points (an app's own record),
  // so it isn't set aside here; a blocker can't be either.
  const canDismiss =
    !handled &&
    flag.state === 'open' &&
    !flag.blocks_close &&
    (flagSeverity(flag) !== 'decide' || !primary)
  const failed = dismiss.error ?? undo.error
  const severity = flagSeverity(flag)
  return (
    <div className="flag-detail">
      <div className="flag-detail__head">
        {handled ? null : severity ? (
          <FlagTag severity={severity} />
        ) : (
          <span className="flag-detail__kind">{KIND_LABEL[flag.kind] ?? flag.kind}</span>
        )}
        <span className="flag-detail__by">
          {`${byline} · ${relativeAgo(flag.created_at, now)}`}
          {flag.run_url ? (
            <>
              {' · '}
              <AppLink href={flag.run_url} className={TEXT_LINK}>
                See the agent’s run
              </AppLink>
            </>
          ) : null}
        </span>
      </div>
      {handled ? (
        <p className="flag-detail__text">
          {dismissedBy
            ? `Dismissed by ${flag.resolved_by?.name ?? 'someone'}: ${flag.resolution ?? ''}`
            : (flag.resolution ?? item.resolution ?? 'The agent closed this.')}
        </p>
      ) : null}
      {!handled && flag.back_again ? (
        <p className="flag-detail__text flag-detail__muted">
          <StatusMark tone="needs-you" label="Back again" size="sm" />{' '}
          {flag.back_again.by.name ?? 'Someone'} dismissed it
          {flag.back_again.at ? ` on ${shortDate(flag.back_again.at)}` : ''}:{' '}
          {flag.back_again.reason}. The agent found something different since.
        </p>
      ) : null}
      {failed ? (
        <p
          className="flag-detail__text"
          role="alert"
          style={{ color: 'var(--ds-accent-danger-ink)' }}
        >
          {failed instanceof ApiError && failed.status === 409
            ? 'This flag changed meanwhile. Reload to see where it stands.'
            : 'That didn’t work. Try again.'}
        </p>
      ) : null}
      {flag.body ? <p className="flag-detail__text">{flag.body}</p> : null}
      {shown.length ? <FactList facts={shown} layout="properties" label="About this flag" /> : null}
      {chasing && owner ? (
        <TellSomeone
          name={flag.title}
          to={owner.name}
          whoHint="Their email or Slack name"
          message={chaseMessage(
            owner,
            flag.entity_label ?? flag.entity ?? 'This company',
            flag.title,
            firstSentence(flag.body, 400),
          )}
          about={`agent flag ${flag.id}`}
          onCancel={() => setChasing(false)}
        />
      ) : asking ? (
        <DismissForm
          busy={dismiss.isPending}
          onDismiss={(reason) => dismiss.mutate(reason)}
          onCancel={() => setAsking(false)}
        />
      ) : (
        <div className="flag-detail__actions">
          {primary ? (
            <PageLink
              item={item}
              href={primary.href}
              primary={Boolean(item.needs_you) && !handled}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              {primary.label}
            </PageLink>
          ) : null}
          {askLink ? (
            <PageLink
              item={item}
              href={askLink}
              primary={false}
              onOpenPage={onOpenPage}
              onMarkRead={onMarkRead}
            >
              Ask about this
            </PageLink>
          ) : null}
          {owner && flag.blocks_close && !handled ? (
            <Button size="small" variant="secondary" onClick={() => setChasing(true)}>
              {`Chase ${owner.name.split(' ')[0] ?? owner.name}`}
            </Button>
          ) : null}
          {mayUndo ? (
            <Button
              size="small"
              variant="secondary"
              onClick={() => undo.mutate()}
              disabled={undo.isPending}
            >
              {undoable ? 'Undo' : 'Reopen'}
            </Button>
          ) : null}
          {canDismiss ? (
            <Button
              ref={dismissButton}
              size="small"
              variant="invisible"
              onClick={() => setAsking(true)}
            >
              Dismiss…
            </Button>
          ) : null}
        </div>
      )}
      <p className="flag-detail__note">
        {handled
          ? 'This item is closed. It stays here as a record.'
          : flag.blocks_close
            ? 'It blocks the close, so it can’t be dismissed. It goes away once it’s fixed at the source.'
            : flagSeverity(flag) === 'decide'
              ? 'You decide this where the button takes you. It goes away once the agent sees it decided.'
              : 'It stays until the agent sees it’s fixed, or you dismiss it with a reason.'}
      </p>
    </div>
  )
}

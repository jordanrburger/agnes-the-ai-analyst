import { useState } from 'react'
import { Button, ButtonInline, Label, Select, Textarea, TextInput } from '@keboola/design'
import { Note, Timestamp } from '../../patterns'
import { ResolveBox, type AwaitingReporterAction } from './IssueAdminPanel'
import { PANEL } from './styles'
import type { IssueDetail } from './types'

const REASSIGN_REASON_MAX_LENGTH = 2000
const DUPLICATE_REASON_MAX_LENGTH = 700

type Triage = NonNullable<IssueDetail['triage']>

const MOVE_LABELS: Record<string, string> = {
  triage: 'Triage assigned it to',
  triage_unsure: 'Triage was unsure and gave it to',
  triage_failed: 'Triage failed and gave it to',
  reassign: 'Reassigned to',
  decline: 'Support declined it, back to',
  withdraw: 'Withdrawn from support to',
}

const STATUS_LABELS: Record<string, string> = {
  resolve: 'Resolved',
  await_reporter: 'Marked waiting on reporter',
  await_undone: 'Back to open',
  reporter_replied: 'Back to open: the reporter replied',
  support_resolve: 'Resolved in the support tracker',
  support_reopen: 'Reopened in the support tracker',
  support_follow_up: 'Reopened on a follow-up support ticket',
  relink: 'Sent to support again',
}

type Move = Triage['moves'][number]

export const MOVE_KIND_LABELS: Record<string, string> = {
  triage: 'Triage assigned it',
  triage_unsure: 'Triage was unsure',
  triage_failed: 'Triage failed',
  reassign: 'Reassigned',
  decline: 'Support declined it',
  withdraw: 'Withdrawn from support',
  duplicate: 'Marked a duplicate',
  duplicate_received: 'A duplicate tracked here',
  ...STATUS_LABELS,
}

function duplicateText(m: Pick<Move, 'move' | 'related_number'>): string | undefined {
  const n = m.related_number == null ? '' : ' #' + m.related_number
  if (m.move === 'duplicate') return 'Marked a duplicate of' + n
  if (m.move === 'duplicate_received') return 'Duplicate' + n + ' tracked here'
  return undefined
}

export function moveText(
  m: Pick<Move, 'move' | 'to_name' | 'from_name' | 'actor' | 'actor_source' | 'related_number'>,
): string {
  const status = duplicateText(m) ?? STATUS_LABELS[m.move]
  const what = status ?? (MOVE_LABELS[m.move] ?? m.move + ' to') + ' ' + m.to_name
  const from = !status && m.from_name ? ' from ' + m.from_name : ''
  const by = m.actor
    ? ' by ' + m.actor + (m.actor_source === 'support_tracker' ? ' in the support tracker' : '')
    : ''
  return what + from + by
}

export interface IssueResponderPanelProps {
  detail: IssueDetail
  triage: Triage
  onReassign: (to: string, reason: string, version: number) => void
  reassigning: boolean
  onResolve: (note: string, version: number) => void
  resolving: boolean
  onMarkDuplicate: (of: string, reason: string, version: number) => void
  markingDuplicate: boolean
  onAwaitingReporter?: (waiting: boolean, version: number) => void
  awaitingReporterPending?: boolean
}

function MarkDuplicate({
  detail,
  triage,
  onMarkDuplicate,
  markingDuplicate,
}: Pick<IssueResponderPanelProps, 'detail' | 'triage' | 'onMarkDuplicate' | 'markingDuplicate'>) {
  const [open, setOpen] = useState(false)
  const [of, setOf] = useState('')
  const [reason, setReason] = useState('')
  if (!triage.marks_duplicate) return null
  if (!open) {
    return (
      <div>
        <ButtonInline type="button" onClick={() => setOpen(true)}>
          Mark as duplicate…
        </ButtonInline>
      </div>
    )
  }
  const original = of.trim().replace(/^#/, '')
  return (
    <div className="tw:flex tw:flex-col tw:gap-2" id="iss-duplicate">
      <Note tone="neutral" id="iss-duplicate-note">
        {'Marking it a duplicate resolves it here and adds its reporter and participants to the original.' +
          (triage.withdraws
            ? ' It is tracked as ' +
              detail.external_key +
              ": support's ticket is closed as withdrawn, and nothing more is sent to it."
            : '')}
      </Note>
      <Label htmlFor="iss-duplicate-of">Duplicate of report</Label>
      <TextInput
        id="iss-duplicate-of"
        value={of}
        onValueChange={setOf}
        placeholder="Report number, such as 42"
        inputMode="numeric"
      />
      <Label htmlFor="iss-duplicate-reason">Reason</Label>
      <Textarea
        id="iss-duplicate-reason"
        value={reason}
        onValueChange={setReason}
        placeholder="Why it is the same problem, in a sentence. Only staff see it."
        maxLength={DUPLICATE_REASON_MAX_LENGTH}
      />
      <div>
        <Button
          type="button"
          variant="secondary"
          disabled={markingDuplicate}
          disabledReason={
            !/^\d+$/.test(original)
              ? 'Enter the number of the original issue.'
              : reason.trim() === ''
                ? 'Give a reason first.'
                : undefined
          }
          onClick={() => onMarkDuplicate(original, reason.trim(), triage.version)}
        >
          Mark as duplicate
        </Button>
      </div>
    </div>
  )
}

function Reassign({
  detail,
  triage,
  onReassign,
  reassigning,
}: Pick<IssueResponderPanelProps, 'detail' | 'triage' | 'onReassign' | 'reassigning'>) {
  const [to, setTo] = useState('')
  const [reason, setReason] = useState('')
  if (detail.status === 'resolved') return null
  if (detail.external_key && !triage.withdraws && !triage.withdrawal) {
    return (
      <p className="tw:text-muted-foreground">
        {'Tracked as ' +
          detail.external_key +
          '. Support resolves it there and the change syncs back here. Moving it to another team would withdraw it from support, which cannot be done for this report here: ask support to decline it on the ticket, and it comes back to the coordinators.'}
      </p>
    )
  }
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {triage.withdraws ? (
        <Note tone="neutral" id="iss-withdraw-note">
          {'Tracked as ' +
            detail.external_key +
            ". Moving it to a team withdraws it from support: support's ticket is closed as withdrawn, and nothing more is sent to it."}
        </Note>
      ) : null}
      {triage.relinks ? (
        <Note tone="neutral" id="iss-relink-note">
          {
            'Support no longer has this report. Reassigning it to the support tracker sends it to support again: support reopens its ticket, or opens a new one, and the report follows it here.'
          }
        </Note>
      ) : null}
      <Label id="iss-reassign-to">Reassign to</Label>
      <Select
        aria-labelledby="iss-reassign-to"
        placeholder="Choose a responder"
        items={triage.reassign_to.map((r) => ({ value: r.id, label: r.name }))}
        value={to}
        onValueChange={(v) => setTo(v ?? '')}
      />
      <Label htmlFor="iss-reassign-reason">Reason</Label>
      <Textarea
        id="iss-reassign-reason"
        value={reason}
        onValueChange={setReason}
        placeholder="Why it belongs with them, in a sentence. Only staff see it."
        maxLength={REASSIGN_REASON_MAX_LENGTH}
      />
      <div>
        <Button
          type="button"
          variant="secondary"
          disabled={reassigning}
          disabledReason={
            to === ''
              ? 'Pick who to reassign to.'
              : reason.trim() === ''
                ? 'Give a reason first.'
                : undefined
          }
          onClick={() => onReassign(to, reason.trim(), triage.version)}
        >
          Reassign
        </Button>
      </div>
    </div>
  )
}

type Withdrawal = NonNullable<Triage['withdrawal']>

function answeredText(withdrawal: Withdrawal): string {
  const key = withdrawal.key
  switch (withdrawal.outcome) {
    case 'withdrawn':
      return 'Withdrawn from support: ' + key + ' was closed as withdrawn.'
    case 'declined':
      return (
        'Not withdrawn: support had already declined ' +
        key +
        ' before the withdrawal reached it. The report stays with its team here.'
      )
    case 'already_resolved':
      return 'Withdrawn from support: support had already resolved ' + key + '.'
    case 'already_closed':
      return 'Withdrawn from support: support had already closed ' + key + '.'
    default:
      return 'Support answered the withdrawal of ' + key + '.'
  }
}

function WithdrawalState({ withdrawal }: { withdrawal: Withdrawal }) {
  if (withdrawal.state === 'refused') {
    return (
      <Note
        tone="neutral"
        icon="danger"
        id="iss-withdrawal"
        role="status"
        heading="Support refused the withdrawal"
        details={
          withdrawal.error ? { summary: 'Technical details', body: withdrawal.error } : undefined
        }
      >
        {'Nothing more is sent to ' + withdrawal.key + '. An admin can clear its link.'}
      </Note>
    )
  }
  return (
    <p className="tw:text-sm tw:text-muted-foreground" id="iss-withdrawal" role="status">
      {withdrawal.state === 'sending'
        ? 'Withdrawing from support: waiting for support to close ' +
          withdrawal.key +
          '. Nothing more is sent to it.'
        : answeredText(withdrawal)}
    </p>
  )
}

type Relink = NonNullable<Triage['relink']>

function relinkAnswer(relink: Relink): string {
  const key = relink.answered_key ?? relink.from_key
  return key === relink.from_key
    ? 'Sent to support again: support reopened ' + key + '.'
    : 'Sent to support again: support took it as ' + key + ', following ' + relink.from_key + '.'
}

function RelinkState({ relink }: { relink: Relink }) {
  if (relink.state === 'refused') {
    return (
      <Note
        tone="neutral"
        icon="danger"
        id="iss-relink"
        role="status"
        heading="Support refused to take it again"
        details={relink.error ? { summary: 'Technical details', body: relink.error } : undefined}
      >
        {
          'Nothing is sent to support meanwhile. Reassign it to the support tracker to try again, or to a team.'
        }
      </Note>
    )
  }
  return (
    <p className="tw:text-sm tw:text-muted-foreground" id="iss-relink" role="status">
      {relink.state === 'sending'
        ? 'Sending to support again: waiting for support to take ' +
          relink.from_key +
          ' again. No new ticket is filed meanwhile.'
        : relinkAnswer(relink)}
    </p>
  )
}

function History({ triage }: { triage: Triage }) {
  if (triage.moves.length === 0) return null
  return (
    <ol className="tw:flex tw:flex-col tw:gap-2" id="iss-responder-history">
      {triage.moves.map((m, i) => (
        <li key={i} className="tw:text-sm">
          <Timestamp value={m.created_at} />
          {' · ' + moveText(m)}
          {m.reason ? <span className="tw:block tw:text-muted-foreground">{m.reason}</span> : null}
        </li>
      ))}
    </ol>
  )
}

export function ResponderHistory({ triage }: { triage: Triage }) {
  return (
    <section className="tw:flex tw:flex-col tw:gap-3" id="iss-responder" style={PANEL}>
      <h3 className="tw:text-sm tw:font-semibold">
        {triage.responder ? 'With ' + triage.responder.name : 'Waiting for triage'}
      </h3>
      <History triage={triage} />
    </section>
  )
}

export function IssueResponderPanel({
  detail,
  triage,
  onReassign,
  reassigning,
  onResolve,
  resolving,
  onMarkDuplicate,
  markingDuplicate,
  onAwaitingReporter,
  awaitingReporterPending = false,
}: IssueResponderPanelProps) {
  const awaitingReporter: AwaitingReporterAction | undefined = onAwaitingReporter
    ? {
        onChange: (waiting) => onAwaitingReporter(waiting, triage.version),
        pending: awaitingReporterPending,
      }
    : undefined
  return (
    <div className="tw:flex tw:flex-col tw:gap-6" key={detail.id}>
      <section className="tw:flex tw:flex-col tw:gap-3" id="iss-responder" style={PANEL}>
        <h3 className="tw:text-sm tw:font-semibold">
          {triage.responder ? 'With ' + triage.responder.name : 'Waiting for triage'}
        </h3>
        {triage.withdrawal ? <WithdrawalState withdrawal={triage.withdrawal} /> : null}
        {triage.relink && triage.moves.at(-1)?.move === 'relink' ? (
          <RelinkState relink={triage.relink} />
        ) : null}
        {triage.responder ? (
          <Reassign
            detail={detail}
            triage={triage}
            onReassign={onReassign}
            reassigning={reassigning}
          />
        ) : null}
        <MarkDuplicate
          detail={detail}
          triage={triage}
          onMarkDuplicate={onMarkDuplicate}
          markingDuplicate={markingDuplicate}
        />
        <History triage={triage} />
      </section>
      <ResolveBox
        detail={detail}
        onResolve={(note) => onResolve(note, triage.version)}
        resolving={resolving}
        trackedNotice={false}
        keyReleased={triage.withdrawal != null}
        awaitingReporter={awaitingReporter}
      />
    </div>
  )
}

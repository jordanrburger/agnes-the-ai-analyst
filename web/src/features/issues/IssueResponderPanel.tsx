import { useState } from 'react'
import { Button, Label, Select, Textarea } from '@keboola/design'
import { Timestamp } from '../../patterns'
import { ResolveBox } from './IssueAdminPanel'
import { PANEL } from './styles'
import type { IssueDetail } from './types'

const REASSIGN_REASON_MAX_LENGTH = 2000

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
  support_resolve: 'Resolved in the support tracker',
  support_reopen: 'Reopened in the support tracker',
  support_follow_up: 'Reopened on a follow-up support ticket',
}

type Move = Triage['moves'][number]

function moveText(m: Move): string {
  const status = STATUS_LABELS[m.move]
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
  const armed = to !== '' && reason.trim() !== '' && !reassigning
  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      {triage.withdraws ? (
        <p className="tw:text-muted-foreground" id="iss-withdraw-note">
          {'Tracked as ' +
            detail.external_key +
            ". Moving it to a team withdraws it from support: support's ticket is closed as withdrawn, and nothing more is sent to it."}
        </p>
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
          disabled={!armed}
          onClick={() => onReassign(to, reason.trim(), triage.version)}
        >
          Reassign
        </Button>
      </div>
    </div>
  )
}

const WITHDRAW_OUTCOMES: Record<string, string> = {
  withdrawn: 'was closed as withdrawn.',
  declined: 'had already been declined by support before the withdraw reached it. The report stays here.',
  already_resolved: 'had already been resolved by support. The report is withdrawn here.',
  already_closed: 'had already been closed by support. The report is withdrawn here.',
}

function withdrawalText(withdrawal: NonNullable<Triage['withdrawal']>): string {
  if (withdrawal.state === 'sending') {
    return (
      'Withdrawing from support: waiting for support to close ' +
      withdrawal.key +
      '. Nothing more is sent to it.'
    )
  }
  if (withdrawal.state === 'refused') {
    return (
      'Support refused the withdraw of ' +
      withdrawal.key +
      (withdrawal.error ? ' (' + withdrawal.error + ')' : '') +
      '. Nothing more is sent to it; an admin can clear the link.'
    )
  }
  return (
    'Withdrawn from support: ' +
    withdrawal.key +
    ' ' +
    (WITHDRAW_OUTCOMES[withdrawal.outcome ?? ''] ?? 'answered ' + (withdrawal.outcome ?? '') + '.')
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
}: IssueResponderPanelProps) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-6" key={detail.id}>
      <section className="tw:flex tw:flex-col tw:gap-3" id="iss-responder" style={PANEL}>
        <h3 className="tw:text-sm tw:font-semibold">
          {triage.responder ? 'With ' + triage.responder.name : 'Waiting for triage'}
        </h3>
        {triage.responder ? (
          <Reassign
            detail={detail}
            triage={triage}
            onReassign={onReassign}
            reassigning={reassigning}
          />
        ) : null}
        {triage.withdrawal ? (
          <p className="tw:text-sm tw:text-muted-foreground" id="iss-withdrawal">
            {withdrawalText(triage.withdrawal)}
          </p>
        ) : null}
        <History triage={triage} />
      </section>
      <ResolveBox
        detail={detail}
        onResolve={(note) => onResolve(note, triage.version)}
        resolving={resolving}
        trackedNotice={false}
        keyReleased={triage.withdrawal !== null && triage.withdrawal !== undefined}
      />
    </div>
  )
}

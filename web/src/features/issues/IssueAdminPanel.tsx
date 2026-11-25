import { useState } from 'react'
import { Button, Label, Textarea } from '@keboola/design'
import {
  AppLink,
  IndexSection,
  QUICK_FILTER_THRESHOLD,
  Timestamp,
  formatAbsolute,
  type Column,
} from '../../patterns'
import { useUrlSearchTerm } from '../../patterns/listState'
import { EXTERNAL_ERROR, PANEL, RESOLVED_BANNER } from './styles'
import type { IssueDetail } from './types'

export const RESOLVE_NOTE_MAX_LENGTH = 4000
export const UNLINK_REASON_MAX_LENGTH = 500

export interface IssueAdminPanelProps {
  detail: IssueDetail
  showResolve?: boolean
  onResolve: (note: string) => void
  resolving: boolean
  onUnlink: (reason: string) => void
  unlinking: boolean
  onAwaitingReporter: (waiting: boolean) => void
  awaitingReporterPending: boolean
}

function unlinkEffect(resolved: boolean): string {
  return resolved
    ? 'Clearing releases this report and its comment thread from the tracker. It stays resolved here and is not filed again — the outbound queue skips resolved reports. It goes on the audit trail with your reason.'
    : 'Clearing releases this report and its comment thread from the tracker and returns both to the outbound queue, so the next send attempt can file it again. It goes on the audit trail with your reason.'
}

function ExternalTracker({
  detail,
  onUnlink,
  unlinking,
}: Pick<IssueAdminPanelProps, 'detail' | 'onUnlink' | 'unlinking'>) {
  const [reason, setReason] = useState('')
  const parked = Boolean(detail.external_error)
  const linked = Boolean(detail.external_key)
  const closed = Boolean(detail.external_replies_closed)
  if (!parked && !linked && !closed) return null

  return (
    <section className="tw:flex tw:flex-col tw:gap-2" id="iss-external" style={PANEL}>
      <h3 className="tw:text-sm tw:font-semibold">External tracker</h3>
      <p>
        {linked
          ? 'Tracked as ' +
            detail.external_key +
            ". That tracker owns this report's status." +
            (closed && detail.replies_open
              ? ' The ticket is closed there, so the next reply moves this report to a follow-up ticket.'
              : '')
          : parked
            ? 'Never filed. The sender stopped retrying this report, so it is out of the outbound queue and nothing will put it back on its own.'
            : 'The support tracker closed replies on this report without naming a ticket. Clearing the link turns replies back on.'}
      </p>
      {parked && (
        <p className="tw:font-mono tw:text-xs" style={EXTERNAL_ERROR}>
          {detail.external_error}
        </p>
      )}
      <p className="tw:text-muted-foreground">{unlinkEffect(detail.status === 'resolved')}</p>
      <Label htmlFor="iss-external-reason">Reason</Label>
      <Textarea
        id="iss-external-reason"
        value={reason}
        onValueChange={setReason}
        placeholder="Why this report is being released, in a sentence."
        maxLength={UNLINK_REASON_MAX_LENGTH}
      />
      <div>
        <Button
          type="button"
          variant="danger"
          disabled={unlinking}
          disabledReason={reason.trim() === '' ? 'Give a reason first.' : undefined}
          onClick={() => onUnlink(reason.trim())}
        >
          Clear external link
        </Button>
      </div>
    </section>
  )
}

export function ResolveBox({
  detail,
  onResolve,
  resolving,
  trackedNotice = true,
  keyReleased = false,
  onAwaitingReporter,
  awaitingReporterPending,
}: Pick<
  IssueAdminPanelProps,
  'detail' | 'onResolve' | 'resolving' | 'onAwaitingReporter' | 'awaitingReporterPending'
> & {
  trackedNotice?: boolean
  keyReleased?: boolean
}) {
  const [note, setNote] = useState('')

  if (detail.status === 'resolved') {
    return (
      <p id="iss-resolved-banner" style={RESOLVED_BANNER}>
        {'Resolved by ' + (detail.resolved_by || '—')}
        {detail.resolved_at ? (
          <>
            {' · '}
            <Timestamp value={detail.resolved_at} />
          </>
        ) : null}
        {detail.resolution_note ? ' — ' + detail.resolution_note : ''}
      </p>
    )
  }
  if (detail.external_key && !keyReleased) {
    if (!trackedNotice) return null
    return (
      <p id="iss-resolved-banner" style={RESOLVED_BANNER}>
        {'Tracked as ' +
          detail.external_key +
          ' — resolve it in the support tracker and it syncs back here. Use the External tracker panel to clear the external link if no tracker holds it any more.'}
      </p>
    )
  }
  return (
    <section className="tw:flex tw:flex-col tw:gap-2" id="iss-resolve-box" style={PANEL}>
      <h3 className="tw:text-sm tw:font-semibold">Resolve</h3>
      <Label htmlFor="iss-resolve-note">Resolution note (optional)</Label>
      <Textarea
        id="iss-resolve-note"
        value={note}
        onValueChange={setNote}
        placeholder="What fixed it, or why it's closed."
        maxLength={RESOLVE_NOTE_MAX_LENGTH}
      />
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          type="button"
          variant="primary"
          disabled={resolving}
          onClick={() => onResolve(note.trim())}
        >
          Resolve
        </Button>
        {detail.awaiting_reporter ? (
          <Button
            type="button"
            variant="secondary"
            disabled={awaitingReporterPending}
            onClick={() => onAwaitingReporter(detail.awaiting_reporter === 'mark')}
          >
            {detail.awaiting_reporter === 'mark' ? 'Mark waiting on reporter' : 'Back to open'}
          </Button>
        ) : null}
      </div>
    </section>
  )
}

type PanelConversation = NonNullable<IssueDetail['session_analysis_conversations']>[number]

function conversationKind(conversation: PanelConversation): string {
  return conversation.source === 'chat' ? 'Chat conversation' : 'Analyst session'
}

const CONVERSATION_COLUMNS: Column<PanelConversation>[] = [
  {
    id: 'conversation',
    header: 'Conversation',
    cell: (conversation) => (
      <AppLink href={conversation.href}>{conversationKind(conversation)}</AppLink>
    ),
  },
  {
    id: 'ended',
    header: 'Ended',
    cell: (conversation) => <Timestamp value={conversation.ended_at} />,
  },
]

function SessionAnalysisConversations({ detail }: Pick<IssueAdminPanelProps, 'detail'>) {
  const { term, setTerm } = useUrlSearchTerm('conversations')
  const conversations = detail.session_analysis_conversations
  if (!conversations || conversations.length === 0) return null
  return (
    <section className="tw:flex tw:flex-col tw:gap-2" id="iss-session-analysis" style={PANEL}>
      <h3 className="tw:text-sm tw:font-semibold">Conversations</h3>
      <p className="tw:text-muted-foreground">
        The conversations session analysis attached to this report, newest first. Only people with
        Transcript access see them.
      </p>
      <IndexSection
        headless
        title="Conversations"
        query={{ data: conversations, isPending: false, isError: false, error: null }}
        search={
          conversations.length > QUICK_FILTER_THRESHOLD
            ? {
                label: 'Search conversations',
                value: term,
                onChange: setTerm,
                searchText: (conversation) => [
                  conversationKind(conversation),
                  conversation.thread_id,
                  formatAbsolute(conversation.ended_at),
                ],
              }
            : undefined
        }
        nothingFound="No conversations match this search."
        body={{
          columns: CONVERSATION_COLUMNS,
          rowKey: (conversation) => conversation.source + ':' + conversation.thread_id,
          tableClassName: 'ds-table',
          messages: { loading: 'Loading conversations', empty: 'No conversations' },
        }}
      />
    </section>
  )
}

export function IssueAdminPanel({
  detail,
  showResolve = true,
  onResolve,
  resolving,
  onUnlink,
  unlinking,
  onAwaitingReporter,
  awaitingReporterPending,
}: IssueAdminPanelProps) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-6" key={detail.id}>
      <SessionAnalysisConversations detail={detail} />
      <ExternalTracker detail={detail} onUnlink={onUnlink} unlinking={unlinking} />
      {showResolve ? (
        <ResolveBox
          detail={detail}
          onResolve={onResolve}
          resolving={resolving}
          keyReleased={detail.triage?.withdrawal != null}
          onAwaitingReporter={onAwaitingReporter}
          awaitingReporterPending={awaitingReporterPending}
        />
      ) : null}
    </div>
  )
}

import { ToolCallApproval } from '@keboola/design'
import { Hand } from '@keboola/design/icons'
import { useState } from 'react'
import { ChatCardEyebrow, CodeBlock, FactList } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { DetailsToggle } from './DetailsToggle'
import type { AdminChangeDecisionCard, AdminChangeOutcome } from './model'

type Status = Parameters<typeof ToolCallApproval>[0]['status']

const STATUS: Readonly<Record<AdminChangeOutcome, Status>> = {
  approved: 'approved',
  executed: 'approved',
  failed: 'rejected',
  declined: 'rejected',
  expired: 'expired',
}

const clock = (iso: string | undefined): string | null => {
  if (!iso) return null
  const at = new Date(iso)
  return Number.isNaN(at.getTime())
    ? null
    : at.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

const outcomeLabel = (card: AdminChangeDecisionCard): string => {
  switch (card.decision) {
    case 'approved':
      return 'Running'
    case 'executed':
      return card.resultStatus && card.resultStatus >= 400
        ? `Ran, the server answered ${card.resultStatus}`
        : 'Ran'
    case 'failed':
      return card.stateReason === 'outcome_unknown' ? 'Outcome unknown' : 'Did not complete'
    case 'declined':
      return 'Not run'
    default:
      return 'Expired'
  }
}

const bodyLabel = (card: AdminChangeDecisionCard): string => {
  return `Request body (${pluralize(card.bodyFields, 'field')}, ${card.hiddenFields} hidden)`
}

export const AdminChangeCard = ({
  card,
  onDecide,
}: {
  card: AdminChangeDecisionCard
  onDecide: (decision: 'run' | 'decline', digest: string) => void
}) => {
  const [submitted, setSubmitted] = useState<'approve' | 'reject'>('approve')
  if (card.decision) {
    return (
      <ToolCallApproval
        status={STATUS[card.decision]}
        statusLabel={outcomeLabel(card)}
        density="record"
        title={card.summary}
      />
    )
  }
  const expires = clock(card.expiresAt)
  const ranBefore = clock(card.identicalRanAt)
  const notices = [
    { tone: 'info' as const, content: `Category: ${card.category}.` },
    ...card.askReason.map((content) => ({ tone: 'warning' as const, content })),
    ...(ranBefore
      ? [{ tone: 'info' as const, content: `The same request already ran at ${ranBefore}.` }]
      : []),
  ]
  const asked = [card.askedBy, expires ? `Expires ${expires}` : null].filter(Boolean).join(' · ')
  return (
    <ToolCallApproval
      status="pending"
      eyebrow={
        <ChatCardEyebrow icon={<Hand aria-hidden />}>
          Your chat asks to make an admin change
        </ChatCardEyebrow>
      }
      title={card.summary}
      notices={notices}
      approveLabel="Run it"
      rejectLabel="Don't run"
      pendingAction={card.sending ? submitted : null}
      shortcutKey="none"
      onApprove={() => {
        setSubmitted('approve')
        onDecide('run', card.digest)
      }}
      onReject={() => {
        setSubmitted('reject')
        onDecide('decline', card.digest)
      }}
    >
      {card.authority && <p>{card.authority}</p>}
      <FactList label="Request" facts={[{ label: 'Asked by', value: asked }]} />
      <CodeBlock label="Request" code={`${card.method} ${card.path}`} wrap />
      {card.body !== null && (
        <DetailsToggle label={bodyLabel(card)}>
          <CodeBlock label="Request body" code={card.body} wrap />
        </DetailsToggle>
      )}
      <DetailsToggle label="Technical details">
        <FactList
          facts={[
            { label: 'Digest', value: card.digest },
            ...card.query.map(([name, value]) => ({
              label: `Query ${name ?? ''}`,
              value: value ?? '',
            })),
          ]}
        />
      </DetailsToggle>
    </ToolCallApproval>
  )
}

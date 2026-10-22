import { useEffect, useRef } from 'react'
import type { ChatApi } from './api'
import { ApprovalDecisionView } from './ApprovalDecisionView'
import type { DecisionCard } from './model'
import { QuestionDecisionView } from './QuestionDecisionView'

export interface DecisionHandlers {
  brand: string
  client: ChatApi
  memory: boolean
  onApproval: (requestId: string, decision: 'allow' | 'deny') => void
  onAnswer: (requestId: string, answers: Record<string, string>) => void
  onDismiss: (requestId: string) => void
}

export const DecisionView = ({
  card,
  handlers,
}: {
  card: DecisionCard
  handlers: DecisionHandlers
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const waiting = card.decision === null
  useEffect(() => {
    if (waiting) ref.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [waiting])
  return (
    <div ref={ref} data-decision-id={card.requestId} className="tailwindcss-preflight">
      {card.kind === 'approval' ? (
        <ApprovalDecisionView
          card={card}
          brand={handlers.brand}
          onDecide={(decision) => handlers.onApproval(card.requestId, decision)}
        />
      ) : (
        <QuestionDecisionView
          card={card}
          brand={handlers.brand}
          onAnswer={(answers) => handlers.onAnswer(card.requestId, answers)}
          onDismiss={() => handlers.onDismiss(card.requestId)}
        />
      )}
    </div>
  )
}

import { announceScroll } from './useStickToBottom'
import { useEffect, useRef } from 'react'
import type { ChatApi } from './api'
import { AdminChangeCard } from './AdminChangeCard'
import { ApprovalDecisionView } from './ApprovalDecisionView'
import type { ApprovalChoice, DecisionCard } from './model'
import { QuestionDecisionView } from './QuestionDecisionView'
import { handFocusOn } from './quickFocus'
import { useLookNext } from '../../patterns'

export interface DecisionHandlers {
  brand: string
  client: ChatApi
  memory: boolean
  quickChoices?: boolean
  focusComposer?: () => void
  onApproval: (requestId: string, decision: ApprovalChoice, change?: string) => void
  onAdminChange?: (requestId: string, decision: 'run' | 'decline', digest: string) => void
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
  const next = useLookNext()
  const quickQuestion = handlers.quickChoices === true || next
  const ref = useRef<HTMLDivElement | null>(null)
  const waiting = card.decision === null
  useEffect(() => {
    if (!waiting || !ref.current) return
    announceScroll(ref.current)
    ref.current.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
  }, [waiting])
  const settle = (quick = handlers.quickChoices === true) => {
    const own = ref.current
    if (quick && own?.contains(document.activeElement))
      handFocusOn(own, () => handlers.focusComposer?.())
  }
  return (
    <div ref={ref} data-decision-id={card.requestId} className="tailwindcss-preflight">
      {card.kind === 'admin_change' ? (
        <AdminChangeCard
          card={card}
          onDecide={(decision, digest) =>
            handlers.onAdminChange?.(card.requestId, decision, digest)
          }
        />
      ) : card.kind === 'approval' ? (
        <ApprovalDecisionView
          card={card}
          brand={handlers.brand}
          quick={handlers.quickChoices === true}
          onDecide={(decision, change) => {
            settle()
            handlers.onApproval(card.requestId, decision, change)
          }}
        />
      ) : (
        <QuestionDecisionView
          card={card}
          brand={handlers.brand}
          quick={quickQuestion}
          onAnswer={(answers) => {
            settle(quickQuestion)
            handlers.onAnswer(card.requestId, answers)
          }}
          onDismiss={() => {
            settle(quickQuestion)
            handlers.onDismiss(card.requestId)
          }}
        />
      )}
    </div>
  )
}

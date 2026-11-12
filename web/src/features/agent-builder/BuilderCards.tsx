import { Note } from '../../patterns'
import { ApprovalDecisionView } from '../chat/ApprovalDecisionView'
import type { ApprovalCard } from '../chat/model'
import { QuestionDecisionView } from '../chat/QuestionDecisionView'
import type { PreviewQuestion } from './previewSession'

export interface BuilderCardsProps {
  question: PreviewQuestion | null
  approval: ApprovalCard | null
  brand: string
  onAnswer: (answers: Record<string, string> | null) => void
  onDecide: (decision: 'allow' | 'deny') => void
}

export function BuilderCards({ question, approval, brand, onAnswer, onDecide }: BuilderCardsProps) {
  return (
    <>
      {question && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          {question.refusal && (
            <Note tone="warn" role="alert">
              {question.refusal}
            </Note>
          )}
          <QuestionDecisionView
            card={{
              kind: 'question',
              requestId: question.requestId,
              questions: question.questions,
              decision: null,
              answers: {},
              sending: false,
            }}
            brand={brand}
            onAnswer={onAnswer}
            onDismiss={() => onAnswer(null)}
          />
        </div>
      )}
      {approval && (
        <ApprovalDecisionView
          card={approval}
          brand={brand}
          onDecide={(decision) => onDecide(decision === 'deny' ? 'deny' : 'allow')}
        />
      )}
    </>
  )
}

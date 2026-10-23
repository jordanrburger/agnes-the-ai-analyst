import { SuggestedPrompt } from '@keboola/design'
import { ArrowRight } from '@keboola/design/icons'

export const StarterQuestions = ({
  questions,
  onPick,
}: {
  questions: readonly string[]
  onPick: (text: string) => void
}) => (
  <div role="group" aria-label="Questions to start with" className="tw:flex tw:flex-col tw:gap-1.5">
    {questions.map((question) => (
      <SuggestedPrompt
        key={question}
        label={question}
        icon={<ArrowRight aria-hidden size={16} />}
        onClick={() => onPick(question)}
      />
    ))}
  </div>
)

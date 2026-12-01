import { Button } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { SidePanel, StateView } from '../../patterns'
import { useAttempt, type SetDetail } from './api'
import { cellResult } from './marks'
import { ResultWord } from './RunGrid'

export interface AttemptPanelProps {
  api: ApiClient
  set: SetDetail
  attemptId: string
  onClose: () => void
}

export function AttemptPanel({ api, set, attemptId, onClose }: AttemptPanelProps) {
  const attempt = useAttempt(api, attemptId)
  const data = attempt.data
  const question = data ? set.questions.find((q) => q.id === data.question_id) : undefined
  return (
    <SidePanel
      open
      onOpenChange={(next) => !next && onClose()}
      title={question?.question ?? 'Answer'}
    >
      {attempt.isPending ? (
        <StateView state="loading" message="Loading answer…" />
      ) : !data ? (
        <StateView
          state="failed"
          message="This answer didn't load."
          action={
            <Button variant="secondary" onClick={() => void attempt.refetch()}>
              Try again
            </Button>
          }
        />
      ) : (
        <ResultWord
          result={cellResult({
            grade: data.answer_grade,
            leak: data.leak,
            status: data.status,
          })}
        />
      )}
    </SidePanel>
  )
}

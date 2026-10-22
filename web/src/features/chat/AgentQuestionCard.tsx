import { Button, ButtonInline, ChatNotice, Textarea } from '@keboola/design'
import { useState } from 'react'
import { errorCode, errorStatus, type ChatApi } from './api'
import {
  AGENT_QUESTION_MAX,
  afterAnswer,
  agentQuestionError,
  agentQuestionStatus,
  canAnswer,
} from './agentQuestion'
import type { AgentQuestion } from './model'

export const AgentQuestionCard = ({
  question,
  client,
}: {
  question: AgentQuestion
  client: ChatApi
}) => {
  const [current, setCurrent] = useState(question)
  const [writing, setWriting] = useState(false)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const send = () => {
    const answer = text.trim()
    if (!answer) {
      setError('Write your answer first.')
      return
    }
    setBusy(true)
    setError('')
    client.answerQuestion(current.question_id, answer).then(
      (outcome) => {
        setBusy(false)
        setWriting(false)
        setCurrent((q) => afterAnswer(q, outcome))
      },
      (failure: unknown) => {
        setBusy(false)
        setError(agentQuestionError(errorCode(failure), errorStatus(failure)))
      },
    )
  }
  return (
    <ChatNotice tone={current.state === 'open' ? 'warn' : 'info'}>
      <div className="tw:flex tw:flex-col tw:gap-2">
        <span>{agentQuestionStatus(current)}</span>
        {canAnswer(current) && !writing && (
          <ButtonInline color="link" onClick={() => setWriting(true)}>
            Answer
          </ButtonInline>
        )}
        {writing && (
          <>
            <Textarea
              aria-label="Your answer"
              maxLength={AGENT_QUESTION_MAX}
              value={text}
              onValueChange={setText}
              disabled={busy}
            />
            <div className="tw:flex tw:items-center tw:gap-2">
              <Button size="small" onClick={send} disabled={busy}>
                Send answer
              </Button>
              <ButtonInline color="link" onClick={() => setWriting(false)} disabled={busy}>
                Cancel
              </ButtonInline>
            </div>
          </>
        )}
        {error && <span role="status">{error}</span>}
      </div>
    </ChatNotice>
  )
}

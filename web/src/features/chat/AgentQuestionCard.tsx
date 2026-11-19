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
  const exchange = current.state === 'open' ? current.exchange : null
  const send = () => {
    const answer = text.trim()
    if (!answer) {
      setError('Write your answer first.')
      return
    }
    submit(exchange ? `${exchange.edit_prefix}${answer}` : answer)
  }
  const edit = () => {
    setText(exchange?.edit_text ?? '')
    setWriting(true)
  }
  const submit = (answer: string) => {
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
        {current.state === 'open' && current.why && <span>{current.why}</span>}
        <span>{agentQuestionStatus(current)}</span>
        {exchange && !writing && (
          <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
            {exchange.choices.map((choice, index) => (
              <Button
                key={choice.answer}
                size="small"
                variant={index === 0 ? 'primary' : 'secondary'}
                title={choice.text}
                onClick={() => submit(choice.answer)}
                disabled={busy}
              >
                {`${exchange.labels.btn_send}: ${choice.label}`}
              </Button>
            ))}
            <ButtonInline color="link" onClick={edit} disabled={busy}>
              {exchange.labels.btn_edit}
            </ButtonInline>
            <ButtonInline color="link" onClick={() => submit('decline')} disabled={busy}>
              {exchange.labels.btn_decline}
            </ButtonInline>
          </div>
        )}
        {!exchange && canAnswer(current) && !writing && (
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
                {exchange ? exchange.labels.btn_send_edited : 'Send answer'}
              </Button>
              <ButtonInline color="link" onClick={() => setWriting(false)} disabled={busy}>
                {exchange ? exchange.labels.btn_cancel : 'Cancel'}
              </ButtonInline>
            </div>
          </>
        )}
        {error && <span role="status">{error}</span>}
      </div>
    </ChatNotice>
  )
}

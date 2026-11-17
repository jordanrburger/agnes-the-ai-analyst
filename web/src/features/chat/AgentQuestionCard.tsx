import { Button, ButtonInline, Textarea } from '@keboola/design'
import { BanIcon, CheckIcon, ClockIcon, MessageCircleIcon } from '@keboola/design/icons'
import { useState } from 'react'
import {
  ChatCard,
  ChatCardActions,
  ChatCardHead,
  ChatOption,
  MarginNote,
  MarkBadge,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { errorCode, errorStatus, type ChatApi } from './api'
import {
  AGENT_QUESTION_MAX,
  afterAnswer,
  agentQuestionError,
  agentQuestionStatus,
  canAnswer,
} from './agentQuestion'
import type { AssistantIdentity } from './AssistantMessage'
import type { AgentQuestion } from './model'

export const AgentQuestionCard = ({
  question,
  client,
  identity,
}: {
  question: AgentQuestion
  client: ChatApi
  identity: AssistantIdentity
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
  const kind = identity.isDefault ? 'default' : 'named'
  const errorLine = error && (
    <span role="status" className="tw:text-sm">
      {error}
    </span>
  )
  if (current.state !== 'open' && !canAnswer(current)) {
    return (
      <MarginNote
        mark={
          <MarkBadge
            mark={<AgentAvatar seed={identity.seed} kind={kind} size={24} />}
            badge={
              current.state === 'expired' ? (
                <ClockIcon />
              ) : current.state === 'answered' ? (
                <CheckIcon />
              ) : (
                <BanIcon />
              )
            }
          />
        }
        label={`${identity.name} asked you`}
      >
        <span>{agentQuestionStatus(current)}</span>
      </MarginNote>
    )
  }
  return (
    <ChatCard label={`Question from ${identity.name}`}>
      <ChatCardHead
        mark={
          <MarkBadge
            mark={
              <AgentAvatar
                seed={identity.seed}
                kind={kind}
                size={28}
                state={current.state === 'open' ? 'attention' : undefined}
              />
            }
            badge={<MessageCircleIcon />}
          />
        }
        title={`${identity.name} asks you`}
        sub={agentQuestionStatus(current)}
      />
      {writing ? (
        <>
          <Textarea
            aria-label="Your answer"
            maxLength={AGENT_QUESTION_MAX}
            value={text}
            onValueChange={setText}
            disabled={busy}
          />
          <ChatCardActions>
            <ButtonInline color="link" onClick={() => setWriting(false)} disabled={busy}>
              {exchange ? exchange.labels.btn_cancel : 'Cancel'}
            </ButtonInline>
            <Button size="small" onClick={send} disabled={busy}>
              {exchange ? exchange.labels.btn_send_edited : 'Send answer'}
            </Button>
          </ChatCardActions>
        </>
      ) : exchange ? (
        <>
          <div className="tw:flex tw:flex-col tw:gap-2">
            {exchange.choices.map((choice) => (
              <ChatOption
                key={choice.answer}
                label={choice.label}
                text={choice.text}
                disabled={busy}
                onClick={() => submit(choice.answer)}
              />
            ))}
          </div>
          <ChatCardActions>
            <ButtonInline color="link" onClick={edit} disabled={busy}>
              {exchange.labels.btn_edit}
            </ButtonInline>
            <ButtonInline color="link" onClick={() => submit('decline')} disabled={busy}>
              {exchange.labels.btn_decline}
            </ButtonInline>
          </ChatCardActions>
        </>
      ) : (
        <ChatCardActions>
          <Button size="small" onClick={() => setWriting(true)}>
            Answer
          </Button>
        </ChatCardActions>
      )}
      {errorLine}
    </ChatCard>
  )
}

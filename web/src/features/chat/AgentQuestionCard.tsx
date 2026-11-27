import { Button, ButtonInline, Textarea } from '@keboola/design'
import { MessageCircleIcon } from '@keboola/design/icons'
import { useState } from 'react'
import {
  ChatCard,
  ChatCardActions,
  ChatCardHead,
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
  const send = () => {
    const answer = text.trim()
    if (!answer) {
      setError('Write your answer first.')
      return
    }
    submit(answer)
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
            badge={<MessageCircleIcon />}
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
      {current.state === 'open' && current.why && <span>{current.why}</span>}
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
              Cancel
            </ButtonInline>
            <Button size="small" onClick={send} disabled={busy}>
              Send answer
            </Button>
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

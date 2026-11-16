import { Button, ButtonInline, MessageBubble, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { LeaveGuard } from '../../patterns/leaveGuard'
import type { ChatApi, QuestionOffer } from './api'
import { questionOfferKey } from './useQuestionOffer'

const MAX_ANSWER = 2000

export const QUESTION_OFFER_COPY = {
  lead: 'Colleagues have asked:',
  ask: 'Do you know?',
  answer: 'Answer',
  notMe: 'Not me',
  stop: "Don't ask me questions like this",
  placeholder: 'Your answer',
  send: 'Send',
  reviewed: 'Your answer is checked before it reaches anyone else.',
  answered: "Thanks. We'll check it before it's shared.",
  declined: "Got it. We won't ask you this one again.",
  stopped: "We won't ask you again. Turn this back on in Settings, Memory.",
  failed: "Couldn't send that. Try again.",
  taken: 'Someone else answered this question already. Thanks anyway.',
} as const

type Settled = 'answered' | 'declined' | 'stopped' | 'taken'

const settledCopy: Record<Settled, string> = {
  answered: QUESTION_OFFER_COPY.answered,
  declined: QUESTION_OFFER_COPY.declined,
  stopped: QUESTION_OFFER_COPY.stopped,
  taken: QUESTION_OFFER_COPY.taken,
}

const initialSettled = (offer: QuestionOffer): Settled | null =>
  offer.outcome === 'answered' ? 'answered' : offer.outcome ? 'declined' : null

const conflictCode = (error: unknown): string | null => {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const code = (error.detail as { detail?: { error?: unknown } } | undefined)?.detail?.error
  return typeof code === 'string' ? code : null
}

export const QuestionOfferCard = ({
  offer,
  chatId,
  seed,
  client,
}: {
  offer: QuestionOffer
  chatId: string
  seed: string
  client: Pick<ChatApi, 'answerQuestionOffer' | 'declineQuestionOffer' | 'stopQuestionOffers'>
}) => {
  const queryClient = useQueryClient()
  const [settled, setSettled] = useState<Settled | null>(() => initialSettled(offer))
  const [answering, setAnswering] = useState(false)
  const [draft, setDraft] = useState('')
  const [error, setError] = useState<string | null>(null)
  const refresh = (next: QuestionOffer | null) => {
    if (next) queryClient.setQueryData(questionOfferKey(chatId), next)
  }
  const fail = (failure: unknown) => {
    if (conflictCode(failure) === 'question_decided') {
      setSettled('taken')
      return
    }
    setError(QUESTION_OFFER_COPY.failed)
  }
  const answer = useMutation({
    mutationFn: (text: string) => client.answerQuestionOffer(offer.ask_id, text),
    onSuccess: (next) => {
      refresh(next)
      setSettled('answered')
    },
    onError: fail,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const decline = useMutation({
    mutationFn: () => client.declineQuestionOffer(offer.ask_id),
    onSuccess: (next) => {
      refresh(next)
      setSettled('declined')
    },
    onError: fail,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const stop = useMutation({
    mutationFn: async () => {
      await client.declineQuestionOffer(offer.ask_id).catch(() => null)
      await client.stopQuestionOffers()
    },
    onSuccess: () => setSettled('stopped'),
    onError: fail,
    meta: { errorShownInline: true, success: { inPlace: true } },
  })
  const busy = answer.isPending || decline.isPending || stop.isPending
  const text = draft.trim()
  return (
    <MessageBubble
      variant="assistant"
      avatar={<AgentAvatar seed={seed} size={24} kind="default" />}
    >
      <LeaveGuard
        dirty={settled === null && answering && draft.trim() !== '' && !answer.isSuccess}
      />
      <section aria-label="A question colleagues asked" className="tw:flex tw:flex-col tw:gap-3">
        <p className="tw:m-0">
          {QUESTION_OFFER_COPY.lead} <em>{offer.question}</em> {QUESTION_OFFER_COPY.ask}
        </p>
        {settled ? (
          <p className="tw:m-0 tw:text-sm" role="status">
            {settledCopy[settled]}
          </p>
        ) : (
          <>
            {answering ? (
              <div className="tw:flex tw:flex-col tw:gap-2">
                <Textarea
                  aria-label={QUESTION_OFFER_COPY.placeholder}
                  placeholder={QUESTION_OFFER_COPY.placeholder}
                  value={draft}
                  maxLength={MAX_ANSWER}
                  disabled={busy}
                  onChange={(event) => setDraft(event.target.value)}
                />
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
                  {QUESTION_OFFER_COPY.reviewed}
                </p>
                <Button
                  className="tw:self-start"
                  size="small"
                  disabled={busy || text === ''}
                  disabledReason={text === '' ? 'Write your answer first.' : undefined}
                  onClick={() => {
                    setError(null)
                    answer.mutate(text)
                  }}
                >
                  {answer.isPending ? 'Sending…' : QUESTION_OFFER_COPY.send}
                </Button>
              </div>
            ) : (
              <div className="tw:flex tw:flex-wrap tw:gap-2">
                <Button
                  size="small"
                  variant="secondary"
                  disabled={busy}
                  onClick={() => setAnswering(true)}
                >
                  {QUESTION_OFFER_COPY.answer}
                </Button>
                <Button
                  size="small"
                  variant="secondary"
                  disabled={busy}
                  onClick={() => {
                    setError(null)
                    decline.mutate()
                  }}
                >
                  {QUESTION_OFFER_COPY.notMe}
                </Button>
              </div>
            )}
            <ButtonInline
              className="tw:self-start tw:text-sm"
              disabled={busy}
              onClick={() => {
                setError(null)
                stop.mutate()
              }}
            >
              {QUESTION_OFFER_COPY.stop}
            </ButtonInline>
          </>
        )}
        {error && (
          <p className="tw:m-0 tw:text-sm tw:text-destructive" role="alert">
            {error}
          </p>
        )}
      </section>
    </MessageBubble>
  )
}

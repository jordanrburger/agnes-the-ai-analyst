import { Button, Checkbox, Label, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import {
  ConfirmAction,
  Note,
  OutcomeView,
  StateView,
  Timestamp,
  pluralize,
} from '../../../patterns'
import { LeaveGuard } from '../../../patterns/leaveGuard'
import {
  ASK_KEYS,
  SETTLED_TEXT,
  askErrorText,
  questionAskApi,
  type QuestionAsk,
} from '../../question-asks/api'
import type { NotificationItem } from '../api'
import { InboxMark } from '../InboxMark'
import { Unavailable } from './Unavailable'
import { PassToOwnersDialog } from '../../improvement/PassToOwnersDialog'
import { currentBrand } from '../../../brand'

export interface QuestionAskPanelProps {
  api: ApiClient
  item: NotificationItem
  askId: string
  now: Date
  onDirtyChange?: (dirty: boolean) => void
}

type Settle =
  | { action: 'answer'; text: string; merge: string[] }
  | { action: 'not_me' }
  | { action: 'dismiss' }
  | { action: 'ask_owners'; reason: string }

const REASON_TEXT: Record<string, string> = {
  metric_owner: 'You own a metric this question is about.',
  get teacher() {
    return `You taught ${currentBrand().full} about this topic before.`
  },
  curator: 'You own this domain.',
  decision_owner: 'You decide for this domain, and nobody closer to the topic could be asked.',
  admin: 'Nobody closer to the topic could be asked, so it came to an admin.',
}

function askedBy(count: number | null | undefined): string {
  const brand = currentBrand().full
  if (!count) return `People asked this in conversations with ${brand}.`
  return `${pluralize(count, 'person', 'people')} asked this in conversations with ${brand}.`
}

export function QuestionAskPanel({ api, item, askId, now, onDirtyChange }: QuestionAskPanelProps) {
  const client = useMemo(() => questionAskApi(api), [api])
  const queryClient = useQueryClient()
  const [text, setText] = useState('')
  const [same, setSame] = useState<ReadonlySet<string>>(new Set())
  const [confirming, setConfirming] = useState(false)
  const [passing, setPassing] = useState(false)
  const ask = useQuery({
    queryKey: ASK_KEYS.ask(askId),
    queryFn: () => client.get(askId),
    retry: false,
  })
  const settle = useMutation<QuestionAsk, Error, Settle>({
    mutationFn: (step) =>
      step.action === 'answer'
        ? client.answer(askId, step.text, step.merge)
        : step.action === 'not_me'
          ? client.notMe(askId)
          : step.action === 'ask_owners'
            ? client.askOwners(askId, step.reason)
            : client.dismiss(askId),
    onSettled: () => void queryClient.invalidateQueries({ queryKey: ASK_KEYS.ask(askId) }),
    meta: { success: { inPlace: true } },
  })
  const dirty = text.trim() !== '' && !settle.isSuccess
  useEffect(() => {
    onDirtyChange?.(dirty)
  }, [dirty, onDirtyChange])
  const mark = (
    <InboxMark
      kind={item.kind}
      targetType={item.target_type}
      size={44}
      classic={{ size: 64, glyph: 28, radius: 16 }}
    />
  )

  if (ask.isPending) return <StateView state="loading" message="Loading the question…" />
  if (ask.isError) {
    const status = ask.error instanceof ApiError ? ask.error.status : 0
    if (status === 403 || status === 404) return <Unavailable />
    return (
      <StateView
        state="failed"
        message="The question couldn't be loaded."
        action={
          <Button size="small" variant="secondary" onClick={() => void ask.refetch()}>
            Try again
          </Button>
        }
      />
    )
  }
  const data = settle.data ?? ask.data
  const lookalikes = data.lookalikes ?? []
  if (data.outcome) {
    return <OutcomeView mark={mark} title={data.subject} description={SETTLED_TEXT[data.outcome]} />
  }
  const busy = settle.isPending
  const step = settle.variables?.action
  const ready = text.trim().length > 0 && !busy
  const toggle = (questionId: string, on: boolean) =>
    setSame((current) => {
      const next = new Set(current)
      if (on) next.add(questionId)
      else next.delete(questionId)
      return next
    })
  return (
    <OutcomeView
      mark={mark}
      title={data.subject}
      description={
        <>
          {askedBy(data.distinct_users)} {data.reason ? REASON_TEXT[data.reason] : null} Asked{' '}
          {data.asked_at ? <Timestamp value={data.asked_at} now={now} /> : null}
        </>
      }
      actions={
        <>
          <Button
            variant="primary"
            size="small"
            disabled={!ready}
            disabledReason={ready || busy ? undefined : 'Type your answer first'}
            onClick={() => settle.mutate({ action: 'answer', text: text.trim(), merge: [...same] })}
          >
            {busy && step === 'answer' ? 'Sending…' : 'Answer'}
          </Button>
          <Button
            variant="secondary"
            size="small"
            disabled={busy}
            onClick={() => settle.mutate({ action: 'not_me' })}
          >
            {busy && step === 'not_me' ? 'Passing on…' : 'Not me'}
          </Button>
          {data.can_ask_decision_owners && (
            <Button
              variant="secondary"
              size="small"
              disabled={busy}
              onClick={() => setPassing(true)}
            >
              Ask the Decision Owners
            </Button>
          )}
          <Button
            variant="invisible"
            size="small"
            disabled={busy}
            onClick={() => setConfirming(true)}
          >
            {busy && step === 'dismiss' ? 'Dismissing…' : 'Dismiss'}
          </Button>
        </>
      }
      footnote={
        data.can_ask_decision_owners
          ? 'Your answer is checked before it reaches anyone else. Not me passes the question to the next person likely to know. Ask the Decision Owners sends it, with your reason, to the people who decide for this area. Dismiss closes it for everyone.'
          : 'Your answer is checked before it reaches anyone else. Not me passes the question to the next person likely to know. Dismiss closes it for everyone.'
      }
    >
      <LeaveGuard dirty={dirty} />
      <PassToOwnersDialog
        open={passing}
        busy={busy && step === 'ask_owners'}
        body="The people who decide for this domain get it as a decision request, first in their list, with your reason. Nobody else is asked it while they decide."
        error={step === 'ask_owners' && settle.error ? askErrorText(settle.error) : undefined}
        onCancel={() => setPassing(false)}
        onConfirm={(reason) =>
          settle.mutate({ action: 'ask_owners', reason }, { onSuccess: () => setPassing(false) })
        }
      />
      <ConfirmAction
        open={confirming}
        title="Dismiss this question for everyone?"
        body={`"${data.subject}" closes for everyone who asked it, and nobody is asked it again. Only an admin can reopen it. If you just don't know the answer, choose Not me instead.`}
        confirmLabel="Dismiss for everyone"
        busyLabel="Dismissing…"
        busy={busy && step === 'dismiss'}
        error={step === 'dismiss' && settle.error ? askErrorText(settle.error) : undefined}
        onCancel={() => setConfirming(false)}
        onConfirm={() =>
          settle.mutate({ action: 'dismiss' }, { onSuccess: () => setConfirming(false) })
        }
      />
      <Textarea
        aria-label="Your answer"
        placeholder="Type your answer…"
        value={text}
        disabled={busy}
        onChange={(event) => setText(event.target.value)}
      />
      {lookalikes.length > 0 && (
        <div className="tw:flex tw:flex-col tw:gap-2 tw:text-left">
          <p className="tw:m-0">
            Questions worded like it. Tick the ones that ask the same thing and your answer closes
            them too.
          </p>
          {lookalikes.map((other) => {
            const id = `ask-${askId}-same-${other.question_id}`
            const merged = same.has(other.question_id)
            return (
              <div key={other.question_id} className="tw:flex tw:items-start tw:gap-2">
                <Checkbox
                  id={id}
                  checked={merged}
                  disabled={busy}
                  onCheckedChange={(checked) => toggle(other.question_id, checked === true)}
                />
                <Label htmlFor={id}>
                  {other.subject} · {merged ? 'Same question, merge' : 'Different'}
                </Label>
              </div>
            )
          })}
        </div>
      )}
      {settle.error && step !== 'dismiss' && step !== 'ask_owners' && (
        <Note tone="danger" role="alert">
          {askErrorText(settle.error)}
        </Note>
      )}
    </OutcomeView>
  )
}

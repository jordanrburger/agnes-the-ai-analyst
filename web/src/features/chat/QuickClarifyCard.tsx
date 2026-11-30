import { Button, Card, type QuestionAnswers, type QuestionStep } from '@keboola/design'
import { useRef, type KeyboardEvent } from 'react'
import { KeyHints } from '../../patterns'
import { ClarifyOptions } from './ClarifyOptions'
import { clarifyHints, clarifySubmitLabel, questionEyebrow } from './clarifyCopy'
import { cardArmed, focusCard } from './quickFocus'
import { clarifyAction, quickKey, startsOwnAnswer } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'
import { forgetQuestionDraft, useQuestionDraft } from './useQuestionDraft'

const isActionButton = (target: EventTarget | null) =>
  target instanceof HTMLButtonElement && !target.hasAttribute('role')

const toggled = (ids: readonly string[], id: string, multi: boolean) =>
  !multi ? [id] : ids.includes(id) ? ids.filter((other) => other !== id) : [...ids, id]

export const QuickClarifyCard = ({
  title,
  steps,
  sending,
  draftId,
  onSubmit,
}: {
  title: string
  steps: readonly [QuestionStep, ...QuestionStep[]]
  sending: boolean
  draftId?: string
  onSubmit: (answers: QuestionAnswers) => void
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  const ownRef = useRef<HTMLInputElement | null>(null)
  const [draft, setDraft] = useQuestionDraft(draftId, steps.length)
  const { current, selections, typed } = draft
  const setCurrent = (step: number) => setDraft((was) => ({ ...was, current: step }))
  useQuickCardFocus(ref, current)
  const step = steps[current - 1] ?? steps[0]
  const multi = step.multiSelect === true
  const last = current >= steps.length
  const chosen = selections[current] ?? []
  const own = typed[current] ?? ''
  const answered = chosen.length > 0 || own.trim() !== ''

  const send = () => {
    forgetQuestionDraft(draftId)
    onSubmit({ selections, customAnswers: typed })
  }
  const advance = () => {
    if (!answered || sending) return
    if (last) send()
    else setCurrent(current + 1)
  }
  const pick = (id: string) =>
    setDraft((was) => ({
      ...was,
      selections: { ...was.selections, [current]: toggled(chosen, id, multi) },
      typed: multi ? was.typed : { ...was.typed, [current]: '' },
    }))
  const clearPick = () =>
    setDraft((was) => ({ ...was, selections: { ...was.selections, [current]: [] } }))
  const write = (value: string) =>
    setDraft((was) => ({
      ...was,
      typed: { ...was.typed, [current]: value },
      selections: !multi && value !== '' ? { ...was.selections, [current]: [] } : was.selections,
    }))

  const onKeyDownCapture = (event: KeyboardEvent<HTMLDivElement>) => {
    if (sending) return
    const card = event.currentTarget
    if (startsOwnAnswer(event.nativeEvent)) {
      event.preventDefault()
      event.stopPropagation()
      write(`${own}${event.key}`)
      ownRef.current?.focus()
      return
    }
    const action = clarifyAction(quickKey(event.nativeEvent), step.options.length)
    if (action === null) return
    if (action.kind !== 'skip' && action.kind !== 'back-to-card' && !cardArmed(card)) {
      event.preventDefault()
      event.stopPropagation()
      return
    }
    if (action.kind === 'next' && isActionButton(event.target)) return
    event.preventDefault()
    event.stopPropagation()
    if (action.kind === 'skip') send()
    else if (action.kind === 'back-to-card') focusCard(card, false)
    else if (action.kind === 'own') ownRef.current?.focus()
    else if (action.kind === 'next') advance()
    else {
      const option = step.options[action.index]
      if (option) pick(option.id)
    }
  }

  return (
    <div
      ref={ref}
      data-quick-card=""
      aria-keyshortcuts="1 2 3 4 5 6 7 8 9 Enter Escape"
      onKeyDownCapture={onKeyDownCapture}
    >
      <div
        data-quick-focus=""
        tabIndex={-1}
        role="group"
        aria-label={`${title}: ${step.question}`}
        className="chat-quick-focus tw:p-0.5 tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring"
      >
        <Card bordered padding="medium">
          <div className="tw:flex tw:flex-col tw:gap-4">
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              {questionEyebrow(title, current, steps.length)}
            </p>
            <div className="tw:flex tw:flex-col tw:gap-1">
              <p className="tw:m-0 tw:text-base tw:font-semibold">{step.question}</p>
              {step.header && (
                <p className="tw:m-0 tw:text-xs tw:text-muted-foreground">{step.header}</p>
              )}
            </div>
            <ClarifyOptions
              key={current}
              question={step.question}
              options={step.options}
              multi={multi}
              chosen={chosen}
              disabled={sending}
              own={{
                inputRef: ownRef,
                value: own,
                onChange: write,
                onConfirm: advance,
                onActivate: clearPick,
              }}
              onPick={pick}
            />
            <div className="tw:sticky tw:bottom-0 tw:z-10 tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:bg-card tw:pb-1 tw:pt-2">
              <div className="chat-decision-hints tw:flex-1">
                <KeyHints align="start" hints={clarifyHints(step.options.length, last)} />
              </div>
              {current > 1 && (
                <Button
                  variant="invisible"
                  size="small"
                  disabled={sending}
                  onClick={() => setCurrent(current - 1)}
                >
                  Back
                </Button>
              )}
              <Button variant="secondary" size="small" disabled={sending} onClick={send}>
                Skip, you choose
              </Button>
              <Button
                size="small"
                disabled={sending}
                disabledReason={answered ? undefined : 'Pick an option or write your own answer'}
                isLoading={sending}
                onClick={advance}
              >
                {clarifySubmitLabel(last, steps.length)}
              </Button>
            </div>
          </div>
        </Card>
      </div>
    </div>
  )
}

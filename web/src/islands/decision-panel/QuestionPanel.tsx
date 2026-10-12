import { Badge, Button, Checkbox, RadioGroup, TextInput } from '@keboola/design'
import { ChevronDown, ChevronUp, CircleHelp } from '@keboola/design/icons'
import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import type { QuestionSpec } from './events'

export const OTHER = '__other__'
const RECOMMENDED = /\s*\(recommended\)\s*$/i

export function shownLabel(label: string) {
  return label.replace(RECOMMENDED, '') || label
}

export function answerFor(q: QuestionSpec, picked: readonly string[], other: string) {
  const labels = picked
    .filter((id) => id !== OTHER)
    .map((id) => q.options[Number(id)]?.label)
    .filter((label): label is string => typeof label === 'string')
  const typed = picked.includes(OTHER) ? other.trim() : ''
  return (typed ? [...labels, typed] : labels).join(', ')
}

type Props = {
  title: string
  questions: readonly QuestionSpec[]
  brand: string
  onSubmit: (answers: Record<string, string>) => void
  onSkip: () => void
}

function OptionText({ label }: { label: string }) {
  const shown = shownLabel(label)
  return (
    <span className="question-panel__label">
      {shown}
      {shown !== label && (
        <Badge variant="pill" color="green-inverse">
          Recommended
        </Badge>
      )}
    </span>
  )
}

export function QuestionPanel({ title, questions, brand, onSubmit, onSkip }: Props) {
  const [step, setStep] = useState(0)
  const [picks, setPicks] = useState<string[][]>(() => questions.map(() => []))
  const [others, setOthers] = useState<string[]>(() => questions.map(() => ''))
  const [collapsed, setCollapsed] = useState(false)
  const baseId = useId()
  const panel = useRef<HTMLElement>(null)
  const focusFollows = useRef(false)
  const toggleButton = useRef<HTMLButtonElement>(null)
  const advance = useRef<number | undefined>(undefined)

  useEffect(() => () => window.clearTimeout(advance.current), [])

  const q = questions[step] ?? questions[0]
  const last = step === questions.length - 1
  const answers = questions.map((x, i) => answerFor(x, picks[i] ?? [], others[i] ?? ''))
  const ready = last ? answers.every(Boolean) : Boolean(answers[step])

  useEffect(() => {
    if (!focusFollows.current) return
    focusFollows.current = false
    const target = panel.current?.querySelector<HTMLElement>(
      '[role="radio"][data-state="checked"], [role="radio"], [role="checkbox"]',
    )
    target?.focus()
  }, [step])

  if (!q) return null

  const toggleCollapsed = () => {
    if (!collapsed && panel.current?.contains(document.activeElement)) toggleButton.current?.focus()
    setCollapsed(!collapsed)
  }

  const goTo = (next: number) => {
    window.clearTimeout(advance.current)
    focusFollows.current = panel.current?.contains(document.activeElement) ?? false
    setStep(Math.max(0, Math.min(questions.length - 1, next)))
  }

  const setPicked = (ids: string[]) => setPicks(picks.map((p, i) => (i === step ? ids : p)))

  const setOther = (value: string) => {
    setOthers(others.map((o, i) => (i === step ? value : o)))
    if (!q.multiSelect) setPicked([OTHER])
    else if (!(picks[step] ?? []).includes(OTHER)) setPicked([...(picks[step] ?? []), OTHER])
  }

  const pickOne = (value: string) => {
    window.clearTimeout(advance.current)
    setPicked([value])
    if (value === OTHER || last) return
    const at = step
    advance.current = window.setTimeout(() => setStep((s) => (s === at ? s + 1 : s)), 220)
  }

  const toggle = (id: string, on: boolean) => {
    const current = picks[step] ?? []
    setPicked(on ? [...current, id] : current.filter((x) => x !== id))
  }

  const next = () => {
    if (!ready) return
    if (!last) {
      goTo(step + 1)
      return
    }
    const result: Record<string, string> = {}
    questions.forEach((x, i) => {
      if (answers[i]) result[x.question] = answers[i]
    })
    onSubmit(result)
  }

  const onOtherKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key !== 'Enter' || e.nativeEvent.isComposing) return
    e.preventDefault()
    next()
  }

  const otherInput = (
    <TextInput
      sizing="small"
      value={others[step] ?? ''}
      onValueChange={setOther}
      onKeyDown={onOtherKey}
      placeholder="Other: type your own answer"
      aria-label="Other answer"
      maxLength={2000}
    />
  )

  const picked = picks[step] ?? []
  const questionId = `question-panel-q${step}`
  const bodyId = `${baseId}-body`

  return (
    <section
      ref={panel}
      className="question-panel"
      aria-label={title}
      data-collapsed={collapsed || undefined}
    >
      <header
        className="question-panel__head"
        onMouseDown={(e) => e.preventDefault()}
        onClick={toggleCollapsed}
      >
        <CircleHelp className="question-panel__icon" aria-hidden />
        <span className="question-panel__title">{title}</span>
        {questions.length > 1 && (
          <span className="question-panel__counter" aria-live="polite">
            {step + 1} of {questions.length}
          </span>
        )}
        <Button
          type="button"
          variant="invisible"
          size="icon-sm"
          className="question-panel__toggle"
          aria-expanded={!collapsed}
          aria-controls={bodyId}
          aria-label={collapsed ? 'Show questions' : 'Hide questions'}
          ref={toggleButton}
          onClick={(e) => {
            e.stopPropagation()
            toggleCollapsed()
          }}
        >
          {collapsed ? <ChevronUp aria-hidden size={16} /> : <ChevronDown aria-hidden size={16} />}
        </Button>
      </header>
      <div id={bodyId} className="question-panel__collapsible" hidden={collapsed}>
        <div className="question-panel__body">
          {q.header && <span className="question-panel__kicker">{q.header}</span>}
          <span id={questionId} className="question-panel__question">
            {q.question}
          </span>
          {q.multiSelect && <span className="question-panel__hint">Select all that apply</span>}
          <div className="question-panel__options">
            {q.multiSelect ? (
              <div
                key={step}
                role="group"
                aria-labelledby={questionId}
                className="question-panel__list"
              >
                {q.options.map((o, i) => (
                  <div key={i} className="question-panel__row">
                    <Checkbox
                      checked={picked.includes(String(i))}
                      onCheckedChange={(on) => toggle(String(i), on)}
                      description={o.description}
                    >
                      <OptionText label={o.label} />
                    </Checkbox>
                  </div>
                ))}
                <div className="question-panel__row question-panel__row--other">
                  <Checkbox
                    checked={picked.includes(OTHER)}
                    onCheckedChange={(on) => toggle(OTHER, on)}
                    aria-label="Other"
                  />
                  {otherInput}
                </div>
              </div>
            ) : (
              <RadioGroup
                key={step}
                orientation="vertical"
                aria-labelledby={questionId}
                value={picked[0] ?? null}
                onValueChange={pickOne}
                className="question-panel__list"
              >
                {q.options.map((o, i) => (
                  <div key={i} className="question-panel__row">
                    <RadioGroup.Item value={String(i)} description={o.description}>
                      <OptionText label={o.label} />
                    </RadioGroup.Item>
                  </div>
                ))}
                <div className="question-panel__row question-panel__row--other">
                  <RadioGroup.Item value={OTHER} aria-label="Other" />
                  {otherInput}
                </div>
              </RadioGroup>
            )}
          </div>
        </div>
        <footer className="question-panel__actions">
          <Button
            variant="invisible"
            size="small"
            onClick={onSkip}
            title={`${brand} continues with its best judgment`}
          >
            Skip
          </Button>
          <span className="question-panel__spacer" />
          {step > 0 && (
            <Button variant="secondary" size="small" onClick={() => goTo(step - 1)}>
              Back
            </Button>
          )}
          <Button variant="primary" size="small" disabled={!ready} onClick={next}>
            {last ? 'Submit' : 'Next'}
          </Button>
        </footer>
      </div>
    </section>
  )
}

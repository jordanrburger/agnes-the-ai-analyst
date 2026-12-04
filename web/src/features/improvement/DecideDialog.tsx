import { Button, FormGroup, Label, RadioGroup, Textarea, TextInput } from '@keboola/design'
import { useEffect, useState } from 'react'
import { AgnesSparkle } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { pluralize } from '../../patterns/pluralize'
import type { OpenQuestion, QuestionDraft, QuestionResolutionBody, QuestionTarget } from './types'
import { useBrand } from '../../brand'

const targets = (
  brand: string,
): ReadonlyArray<{ target: QuestionTarget; label: string; description: string }> => [
  {
    target: 'decision',
    label: 'Company decision',
    description:
      'A business call or rule, recorded in your name. It takes effect now and closes the question.',
  },
  {
    target: 'memory',
    label: 'Company memory',
    description: `A fact ${brand} should know. It goes to Review as a proposal and is used once it passes its checks.`,
  },
  {
    target: 'metric',
    label: 'Metric definition',
    description:
      'How a number is calculated. It is proposed as a note on the metric for semantic-layer review.',
  },
]

const ACTION: Record<QuestionTarget, { idle: string; busy: string }> = {
  decision: { idle: 'Record decision', busy: 'Recording…' },
  memory: { idle: 'Send to memory', busy: 'Sending…' },
  metric: { idle: 'Propose on metric', busy: 'Proposing…' },
}

const draftFailed = (brand: string): Record<NonNullable<QuestionDraft['failure']>, string> => ({
  no_model: `No model is set up for ${brand} on this instance. Write the answer yourself.`,
  model_failed: `${brand} could not draft an answer this time. Try again, or write it yourself.`,
  nothing_drafted: `${brand} had nothing to draft for this question. Write the answer yourself.`,
})

export function DecideDialog({
  question,
  metricNotes,
  decisions,
  busy,
  error,
  onDraft,
  onCancel,
  onDecide,
}: {
  question: OpenQuestion | null
  metricNotes: boolean
  decisions: boolean
  busy: boolean
  error?: string
  onDraft: (question: OpenQuestion) => Promise<QuestionDraft>
  onCancel: () => void
  onDecide: (body: QuestionResolutionBody) => void
}) {
  const brand = useBrand()
  const failedText = draftFailed(brand.full)
  const [text, setText] = useState('')
  const firstTarget: QuestionTarget = decisions ? 'decision' : 'memory'
  const [target, setTarget] = useState<QuestionTarget>(firstTarget)
  const [title, setTitle] = useState('')
  const [metric, setMetric] = useState('')
  const [draft, setDraft] = useState<QuestionDraft | null>(null)
  const [askingAgnes, setAskingAgnes] = useState(false)
  const [draftError, setDraftError] = useState<string | null>(null)

  const [shown, setShown] = useState<OpenQuestion | null>(question)

  useEffect(() => {
    if (!question) return
    setShown(question)
    setText('')
    setTarget(firstTarget)
    setTitle(question.subject.slice(0, 200))
    setMetric('')
    setDraft(null)
    setDraftError(null)
  }, [question, firstTarget])

  const offered = (t: QuestionTarget) =>
    (metricNotes || t !== 'metric') && (decisions || t !== 'decision')
  const choices = targets(brand.full).filter((t) => offered(t.target))
  const suggested = draft?.destination ?? null

  const askAgnes = () => {
    if (!question) return
    setAskingAgnes(true)
    setDraftError(null)
    onDraft(question)
      .then(
        (result) => {
          setDraft(result)
          if (result.answer) setText(result.answer)
          else setDraftError(result.failure ? failedText[result.failure] : failedText.model_failed)
          if (result.destination && offered(result.destination)) {
            setTarget(result.destination)
          }
        },
        () => setDraftError(failedText.model_failed),
      )
      .finally(() => setAskingAgnes(false))
  }

  const missing =
    text.trim() === ''
      ? 'Write or draft the answer first.'
      : target === 'decision' && title.trim() === ''
        ? 'Give the decision a title.'
        : target === 'metric' && metric.trim() === ''
          ? 'Name the metric the note goes on.'
          : undefined

  const submit = () => {
    if (missing) return
    onDecide({
      target,
      text: text.trim(),
      ...(target === 'decision' ? { title: title.trim() } : {}),
      ...(target === 'metric' ? { metric_address: metric.trim() } : {}),
    })
  }

  const people = shown?.distinct_users ?? 0
  return (
    <DialogShell
      open={question !== null}
      title="Decide this question"
      body={shown?.subject}
      initialFocusId="imp-decide-text"
      onDismiss={onCancel}
      dirty={
        !busy &&
        (text.trim() !== '' ||
          metric.trim() !== '' ||
          (question !== null && title !== question.subject.slice(0, 200)))
      }
      error={error}
      size="large"
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={busy || askingAgnes} disabledReason={missing}>
            {busy ? ACTION[target].busy : ACTION[target].idle}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="imp-decide-text">Answer</Label>
        <Textarea
          id="imp-decide-text"
          value={text}
          onValueChange={setText}
          maxLength={2000}
          disabled={busy || askingAgnes}
        />
        <Button
          type="button"
          variant="secondary"
          size="small"
          onClick={askAgnes}
          disabled={busy || askingAgnes}
        >
          <AgnesSparkle size={14} />
          {askingAgnes
            ? 'Drafting…'
            : text.trim() === ''
              ? `Draft with ${brand.full}`
              : 'Draft again'}
        </Button>
        {draftError ? <FormGroup.Help>{draftError}</FormGroup.Help> : null}
      </FormGroup>
      <FormGroup>
        <Label id="imp-decide-target">Where the answer goes</Label>
        <RadioGroup<QuestionTarget>
          variant="radio-block"
          aria-labelledby="imp-decide-target"
          value={target}
          disabled={busy}
          onValueChange={setTarget}
        >
          {choices.map((choice) => (
            <RadioGroup.Item
              key={choice.target}
              value={choice.target}
              description={
                suggested === choice.target && draft?.reason
                  ? `${choice.description} ${brand.full} suggests this: ${draft.reason}`
                  : choice.description
              }
            >
              {suggested === choice.target ? `${choice.label} (suggested)` : choice.label}
            </RadioGroup.Item>
          ))}
        </RadioGroup>
        <FormGroup.Help>
          {people > 0
            ? `${pluralize(people, 'person', 'people')} asked this. Each one who can see the result is told, with the question in their own words: at once for a decision or a metric note, once it is approved for memory.`
            : 'Nobody is told: no person is recorded as asking it.'}
        </FormGroup.Help>
      </FormGroup>
      {target === 'decision' ? (
        <FormGroup>
          <Label htmlFor="imp-decide-title">Decision title</Label>
          <TextInput
            id="imp-decide-title"
            value={title}
            maxLength={200}
            disabled={busy}
            onValueChange={setTitle}
          />
        </FormGroup>
      ) : null}
      {target === 'metric' ? (
        <FormGroup>
          <Label htmlFor="imp-decide-metric">Metric</Label>
          <TextInput
            id="imp-decide-metric"
            value={metric}
            maxLength={500}
            placeholder="model#metric:utilization_rate"
            disabled={busy}
            onValueChange={setMetric}
          />
        </FormGroup>
      ) : null}
    </DialogShell>
  )
}

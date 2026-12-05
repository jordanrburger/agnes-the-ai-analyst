import { Button, Stepper, type StepStatus } from '@keboola/design'
import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { SidePanel, type SidePanelProps } from './SidePanel'
import { StateView } from './StateView'

export interface PanelStepsIndicatorProps {
  label: string
  steps: readonly string[]
  current: number
  skipped?: readonly number[]
}

const MANY_STEPS = 4

function statusOf(index: number, current: number, skipped: readonly number[]): StepStatus {
  if (skipped.includes(index)) return 'upcoming'
  if (index < current) return 'complete'
  if (index === current) return 'active'
  return 'upcoming'
}

export function PanelStepsIndicator({
  label,
  steps,
  current,
  skipped = [],
}: PanelStepsIndicatorProps) {
  return (
    <Stepper aria-label={label} data-panel-steps={steps.length > MANY_STEPS ? 'many' : ''}>
      {steps.map((step, index) => (
        <Stepper.Step
          key={step}
          status={statusOf(index, current, skipped)}
          aria-current={index === current ? 'step' : undefined}
        >
          <Stepper.StepIndicator />
          <Stepper.StepLabel className="panel-steps__label">{step}</Stepper.StepLabel>
        </Stepper.Step>
      ))}
    </Stepper>
  )
}

const NON_SUBMITTING_INPUTS = new Set([
  'button',
  'checkbox',
  'color',
  'file',
  'hidden',
  'image',
  'radio',
  'range',
  'reset',
  'submit',
])

function submitsOnEnter(target: EventTarget) {
  return target instanceof HTMLInputElement && !NON_SUBMITTING_INPUTS.has(target.type)
}

export type PanelStepCheck = string | null | void | Promise<string | null | void>

export interface PanelStepAlternative {
  label: string
  busyLabel?: string
  run?: () => PanelStepCheck
}

export interface PanelStep {
  label: string
  body: ReactNode
  validate?: () => PanelStepCheck
  clearsError?: (message: string) => boolean
  submitLabel?: string
  busyLabel?: string
  alternative?: PanelStepAlternative
  finishes?: boolean
  holding?: boolean
}

export interface PanelStepsResult {
  label: string
  body: ReactNode
  doneLabel?: string
}

export interface PanelStepsProps extends Omit<SidePanelProps, 'children' | 'footer'> {
  label: string
  steps: readonly PanelStep[]
  finishLabel: string
  busyLabel?: string
  busy?: boolean
  onFinish: () => PanelStepCheck
  result?: PanelStepsResult
}

function messageOf(error: unknown) {
  return error instanceof Error && error.message ? error.message : 'Something went wrong.'
}

type Pending = 'validate' | 'finish' | 'alternative' | null

export function PanelSteps({
  label,
  steps,
  finishLabel,
  busyLabel,
  busy = false,
  onFinish,
  result,
  open,
  onOpenChange,
  ...panel
}: PanelStepsProps) {
  const formId = useId()
  const [current, setCurrent] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState<Pending>(null)
  const [finishedAt, setFinishedAt] = useState<number | null>(null)
  const [progressed, setProgressed] = useState(false)
  const [wasOpen, setWasOpen] = useState(open)
  const run = useRef(0)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setCurrent(0)
      setError(null)
      setPending(null)
      setFinishedAt(null)
      setProgressed(false)
    }
  }

  useEffect(() => {
    run.current += 1
  }, [open])

  const index = Math.min(current, steps.length - 1)
  const step = steps[index]
  const last = index === steps.length - 1
  const working = busy || pending !== null
  const shown = finishedAt !== null ? result : undefined
  const finished = shown !== undefined

  const finish = (at: number, closeWithoutResult: boolean) => {
    if (result) setFinishedAt(at)
    else if (closeWithoutResult) onOpenChange(false)
  }

  const attempt = async (
    kind: Exclude<Pending, null>,
    check: (() => PanelStepCheck) | undefined,
    then: () => void,
  ) => {
    const ticket = ++run.current
    setError(null)
    let outcome: string | null | void
    try {
      const value = check?.()
      if (value instanceof Promise) {
        setPending(kind)
        outcome = await value
      } else {
        outcome = value
      }
    } catch (caught) {
      outcome = messageOf(caught)
    }
    if (ticket !== run.current) return
    setPending(null)
    if (outcome) {
      setError(outcome)
      return
    }
    then()
  }

  const advance = () => {
    if (working || !step) return
    void attempt('validate', step.validate, () => {
      if (step.finishes && !last) {
        finish(index, true)
        return
      }
      if (!last) {
        setCurrent(index + 1)
        setProgressed(true)
        return
      }
      void attempt('finish', onFinish, () => finish(index, false))
    })
  }

  const takeAlternative = (alternative: PanelStepAlternative) => {
    if (working) return
    void attempt('alternative', alternative.run, () => finish(index, true))
  }

  const back = () => {
    setError(null)
    setCurrent(index - 1)
  }

  const close = () => onOpenChange(false)

  const indicatorSteps = steps.map((s) => s.label)
  if (result) indicatorSteps.push(result.label)
  const skipped =
    finishedAt !== null && finished
      ? indicatorSteps.map((_, i) => i).filter((i) => i > finishedAt && i < steps.length)
      : []

  const submitText = (() => {
    if (pending === 'validate' && step?.busyLabel) return step.busyLabel
    if ((pending === 'finish' || (busy && last)) && busyLabel) return busyLabel
    if (step?.submitLabel) return step.submitLabel
    return last ? finishLabel : 'Continue'
  })()

  const alternative = step?.alternative
  const footer = shown ? (
    <Button type="button" variant="primary" onClick={() => onOpenChange(false)}>
      {shown.doneLabel ?? 'Done'}
    </Button>
  ) : (
    <>
      {index > 0 && (
        <Button type="button" variant="secondary" onClick={back} disabled={working}>
          Back
        </Button>
      )}
      {!step?.holding && (
        <Button type="button" variant="invisible" onClick={close} disabled={busy}>
          Cancel
        </Button>
      )}
      {alternative && (
        <Button
          type="button"
          variant="secondary"
          onClick={() => takeAlternative(alternative)}
          isLoading={pending === 'alternative'}
          disabled={working}
        >
          {pending === 'alternative' && alternative.busyLabel
            ? alternative.busyLabel
            : alternative.label}
        </Button>
      )}
      <Button
        type="submit"
        form={formId}
        variant="primary"
        isLoading={pending === 'validate' || pending === 'finish'}
        disabled={working || step?.holding === true}
        disabledReason={step?.holding ? 'Wait until this step has finished.' : undefined}
      >
        {submitText}
      </Button>
    </>
  )

  return (
    <SidePanel
      {...panel}
      open={open}
      onOpenChange={onOpenChange}
      footer={footer}
      dirty={panel.dirty || (progressed && !finished)}
    >
      <PanelStepsIndicator
        label={label}
        steps={indicatorSteps}
        current={finished ? indicatorSteps.length - 1 : index}
        skipped={skipped}
      />
      {shown ? (
        <div className="tw:flex tw:flex-col tw:gap-4 tw:pt-4">{shown.body}</div>
      ) : (
        <form
          id={formId}
          noValidate
          className="tw:flex tw:flex-col tw:gap-4 tw:pt-4"
          onKeyDown={(event) => {
            if (last && event.key === 'Enter' && submitsOnEnter(event.target)) {
              event.preventDefault()
            }
          }}
          onSubmit={(event) => {
            event.preventDefault()
            advance()
          }}
        >
          {step?.body}
          {error && !step?.clearsError?.(error) && <StateView state="failed" message={error} />}
        </form>
      )}
    </SidePanel>
  )
}

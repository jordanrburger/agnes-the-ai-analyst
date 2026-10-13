import { Button, Stepper, type StepStatus } from '@keboola/design'
import { useId, useState, type ReactNode } from 'react'
import { SidePanel, type SidePanelProps } from './SidePanel'
import { StateView } from './StateView'

export interface PanelStepsIndicatorProps {
  label: string
  steps: readonly string[]
  current: number
  skipped?: readonly number[]
}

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
    <Stepper aria-label={label} data-panel-steps="">
      {steps.map((step, index) => (
        <Stepper.Step
          key={step}
          status={statusOf(index, current, skipped)}
          aria-current={index === current ? 'step' : undefined}
        >
          <Stepper.StepIndicator />
          <Stepper.StepLabel>{step}</Stepper.StepLabel>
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

export interface PanelStep {
  label: string
  body: ReactNode
  validate?: () => string | null
}

export interface PanelStepsProps extends Omit<SidePanelProps, 'children' | 'footer'> {
  label: string
  steps: readonly PanelStep[]
  finishLabel: string
  busyLabel?: string
  busy?: boolean
  onFinish: () => void
}

export function PanelSteps({
  label,
  steps,
  finishLabel,
  busyLabel,
  busy = false,
  onFinish,
  open,
  onOpenChange,
  ...panel
}: PanelStepsProps) {
  const formId = useId()
  const [current, setCurrent] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [wasOpen, setWasOpen] = useState(open)
  if (open !== wasOpen) {
    setWasOpen(open)
    if (open) {
      setCurrent(0)
      setError(null)
    }
  }

  const index = Math.min(current, steps.length - 1)
  const step = steps[index]
  const last = index === steps.length - 1

  const advance = () => {
    if (busy || !step) return
    const message = step.validate?.() ?? null
    setError(message)
    if (message) return
    if (last) onFinish()
    else setCurrent(index + 1)
  }

  const back = () => {
    setError(null)
    setCurrent(index - 1)
  }

  const footer = (
    <>
      {index > 0 && (
        <Button type="button" variant="secondary" onClick={back} disabled={busy}>
          Back
        </Button>
      )}
      <Button type="button" variant="invisible" onClick={() => onOpenChange(false)} disabled={busy}>
        Cancel
      </Button>
      <Button type="submit" form={formId} variant="primary" disabled={busy}>
        {last ? (busy && busyLabel ? busyLabel : finishLabel) : 'Continue'}
      </Button>
    </>
  )

  return (
    <SidePanel {...panel} open={open} onOpenChange={onOpenChange} footer={footer}>
      <PanelStepsIndicator label={label} steps={steps.map((s) => s.label)} current={index} />
      <form
        id={formId}
        noValidate
        className="tw:contents"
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
        {error && <StateView state="failed" message={error} />}
      </form>
    </SidePanel>
  )
}

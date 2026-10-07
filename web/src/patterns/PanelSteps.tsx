import { Stepper, type StepStatus } from '@keboola/design'

export interface PanelStepsProps {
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

export function PanelSteps({ label, steps, current, skipped = [] }: PanelStepsProps) {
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

import { Stepper, type StepStatus } from '@keboola/design'

export interface PanelStepsProps {
  label: string
  steps: readonly string[]
  current: number
}

function statusOf(index: number, current: number): StepStatus {
  if (index < current) return 'complete'
  if (index === current) return 'active'
  return 'upcoming'
}

export function PanelSteps({ label, steps, current }: PanelStepsProps) {
  return (
    <Stepper aria-label={label} data-panel-steps="">
      {steps.map((step, index) => (
        <Stepper.Step
          key={step}
          status={statusOf(index, current)}
          aria-current={index === current ? 'step' : undefined}
        >
          <Stepper.StepIndicator />
          <Stepper.StepLabel>{step}</Stepper.StepLabel>
        </Stepper.Step>
      ))}
    </Stepper>
  )
}

import { lazy, Suspense, useMemo } from 'react'
import { FactList, StateView, type Fact } from '../../patterns'
import { buildFlow, countSteps, plural, summarizeSteps, triggerText } from './present'
import type { Definition, WorkflowShow } from './types'

const Figure = lazy(() =>
  import('../../patterns/ProseBlocks').then((module) => ({ default: module.DiagramFigure })),
)

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

export function DiagramTab({ show }: { show: WorkflowShow }) {
  const definition = show.version?.definition as Definition | null | undefined
  const flow = useMemo(() => (definition ? buildFlow(definition) : ''), [definition])
  const steps = useMemo(() => (definition ? summarizeSteps(definition) : []), [definition])
  if (!definition || !show.version) {
    return (
      <StateView
        state="empty"
        message="This workflow has no saved version yet, so there is nothing to draw."
      />
    )
  }
  const counts = countSteps(steps)
  const about: Fact[] = [
    { label: 'Goal', value: text(definition.goal) || '—' },
    { label: 'Starts', value: triggerText(definition) },
    {
      label: 'Made of',
      value: [
        plural(counts.steps, 'step'),
        plural(counts.agents, 'agent step'),
        plural(counts.actions, 'action'),
        plural(counts.people, 'person step'),
      ].join(', '),
    },
  ]
  const description = text(definition.description)
  return (
    <div className="tw:flex tw:flex-col tw:gap-6">
      <FactList facts={about} layout="properties" label="About this workflow" />
      {description && <p className="tw:m-0 tw:max-w-prose">{description}</p>}
      <Suspense fallback={<StateView state="loading" message="Drawing the workflow…" />}>
        <Figure
          source={flow}
          title="Workflow diagram"
          caption={`Version ${show.version.version_number}, drawn from its definition.`}
        />
      </Suspense>
      <FactList
        facts={steps.map((step) => ({ label: step.path, value: step.text }))}
        layout="properties"
        label="What happens, in order"
      />
    </div>
  )
}

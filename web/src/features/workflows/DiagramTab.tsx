import { useRouterState } from '@tanstack/react-router'
import { lazy, Suspense, useCallback, useMemo, useState } from 'react'
import { FactList, StateView, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import type { ApiClient } from '../../api/client'
import { diagramModel, stepAnchor, WORKFLOW_LANES } from './diagram'
import { RunOverlayDiagram } from './RunOverlay'
import { countSteps, plural, summarizeSteps, triggerText } from './present'
import type { Definition, WorkflowShow } from './types'

const FlowDiagram = lazy(() =>
  import('../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function reveal(anchor: string): void {
  const row = document.getElementById(anchor)
  if (!row) return
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  row.tabIndex = -1
  row.focus({ preventScroll: true })
  row.scrollIntoView({ block: 'center', behavior: calm ? 'auto' : 'smooth' })
}

export function DiagramTab({ show, api }: { show: WorkflowShow; api: ApiClient }) {
  const definition = show.version?.definition as Definition | null | undefined
  const model = useMemo(() => (definition ? diagramModel(definition) : null), [definition])
  const steps = useMemo(() => (definition ? summarizeSteps(definition) : []), [definition])
  const laneOf = useMemo(() => {
    const out = new Map<string, string>()
    for (const node of model?.nodes ?? []) {
      const info = model?.info.get(node.id)
      const label = WORKFLOW_LANES.find((lane) => lane.id === node.lane)?.label
      if (label && info?.stepKey && !info.gate && !out.has(info.path)) out.set(info.path, label)
    }
    return out
  }, [model])
  const search = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const fromUrl = typeof search.run === 'string' && search.run !== ''
  const [selected, setSelected] = useState<string | null>(null)
  const open = useCallback(
    (id: string) => {
      const path = model?.info.get(id)?.path
      if (path === undefined) return
      setSelected(id)
      reveal(stepAnchor(path))
    },
    [model],
  )
  if (!definition || !show.version || !model) {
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
      <SectionCard
        id="workflow-diagram"
        title="Workflow diagram"
        description={`Version ${show.version.version_number}, drawn from its definition. Select a step to jump to its description below.`}
      >
        {show.can_manage === true || fromUrl ? (
          <RunOverlayDiagram
            api={api}
            show={show}
            plain={model}
            plainSelected={selected}
            onPlainOpen={open}
          />
        ) : (
          <Suspense fallback={<StateView state="loading" message="Drawing the workflow…" />}>
            <FlowDiagram
              label="Workflow diagram"
              nodes={model.nodes}
              edges={model.edges}
              lanes={WORKFLOW_LANES}
              selectedId={selected}
              onOpen={open}
            />
          </Suspense>
        )}
      </SectionCard>
      <FactList
        facts={steps.map((step) => ({
          label: step.path,
          value: laneOf.has(step.path) ? `${step.text} · ${laneOf.get(step.path)}` : step.text,
          id: stepAnchor(step.path),
          title: step.exact || undefined,
        }))}
        layout="properties"
        label="What happens, in order"
      />
    </div>
  )
}

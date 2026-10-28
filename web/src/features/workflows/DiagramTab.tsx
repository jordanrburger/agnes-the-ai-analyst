import { useRouterState } from '@tanstack/react-router'
import { lazy, Suspense, useCallback, useMemo, useState } from 'react'
import { FactList, IconButton, StateView, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import type { ApiClient } from '../../api/client'
import { diagramModel, stepAnchor, WORKFLOW_LANES } from './diagram'
import { CollectionName, RunOverlayDiagram } from './RunOverlay'
import { countSteps, plural, summarizeSteps, triggerText, type StepSummary } from './present'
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

function collectionOf(step: StepSummary): string | undefined {
  return step.details.find((detail) => detail.collection)?.collection
}

export function DiagramTab({
  show,
  api,
  panel = false,
  onDesign,
}: {
  show: WorkflowShow
  api: ApiClient
  panel?: boolean
  onDesign?: () => void
}) {
  const definition = show.version?.definition as Definition | null | undefined
  const model = useMemo(() => (definition ? diagramModel(definition) : null), [definition])
  const steps = useMemo(() => (definition ? summarizeSteps(definition) : []), [definition])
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
      {!panel && <FactList facts={about} layout="properties" label="About this workflow" />}
      {!panel && description && <p className="tw:m-0 tw:max-w-prose">{description}</p>}
      <SectionCard
        id="workflow-diagram"
        title="Workflow diagram"
        actions={
          onDesign && (
            <IconButton
              variant="secondary"
              label="Edit this workflow with the designer chat"
              onClick={onDesign}
            >
              Edit with designer
            </IconButton>
          )
        }
        description={`Version ${show.version.version_number}, drawn from its definition. Select a step to jump to its description below.`}
      >
        {!panel && (show.can_manage === true || fromUrl) ? (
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
          value: collectionOf(step) ? (
            <>
              {step.line} <CollectionName api={api} id={collectionOf(step)!} />
            </>
          ) : (
            step.line
          ),
          id: stepAnchor(step.path),
          title: step.exact || undefined,
        }))}
        layout="properties"
        label="What happens, in order"
      />
    </div>
  )
}

import { useRouterState } from '@tanstack/react-router'
import { Button, Label, Select } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { lazy, Suspense, useCallback, useId, useMemo, useState } from 'react'
import { FactList, IconButton, StateView, type Fact } from '../../patterns'
import { SectionCard } from '../../patterns/SectionCard'
import type { ApiClient } from '../../api/client'
import { workflowsApi } from './api'
import { diagramModel, stepAnchor, WORKFLOW_LANES } from './diagram'
import { DEFINITION_KEY } from './keys'
import { versionChoices } from './runVersion'
import { workflowError } from './errors'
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
  const client = useMemo(() => workflowsApi(api), [api])
  const selectId = useId()
  const id = show.artifact_id
  const head = show.versions[0]?.version_number ?? show.version?.version_number ?? null
  const active = show.active_version ?? null
  const choices = panel ? [] : versionChoices(active, head)
  const [picked, setPicked] = useState<number | null>(null)
  const wanted = panel ? (show.version?.version_number ?? null) : (picked ?? active ?? head)
  const loaded = wanted !== null && show.version?.version_number === wanted
  const fetched = useQuery({
    queryKey: DEFINITION_KEY(id, wanted),
    queryFn: async () => (await client.show(id, wanted)).version ?? null,
    enabled: wanted !== null && !loaded,
    retry: false,
  })
  const version = loaded ? show.version : fetched.data
  const definition = version?.definition as Definition | null | undefined
  const model = useMemo(() => (definition ? diagramModel(definition) : null), [definition])
  const steps = useMemo(() => (definition ? summarizeSteps(definition) : []), [definition])
  const search = useRouterState({ select: (state) => state.location.search }) as Record<
    string,
    unknown
  >
  const fromUrl = typeof search.run === 'string' && search.run !== ''
  const [selected, setSelected] = useState<string | null>(null)
  const open = useCallback(
    (stepId: string) => {
      const path = model?.info.get(stepId)?.path
      if (path === undefined) return
      setSelected(stepId)
      reveal(stepAnchor(path))
    },
    [model],
  )
  if (wanted === null) {
    return (
      <StateView
        state="empty"
        message="This workflow has no saved version yet, so there is nothing to draw."
      />
    )
  }
  if (!loaded && fetched.isPending) {
    return <StateView state="loading" message="Loading the definition…" />
  }
  if (!loaded && fetched.isError) {
    return <StateView state="failed" message={workflowError(fetched.error)} />
  }
  if (!definition || !version || !model) {
    return <StateView state="empty" message="This version has no definition to draw." />
  }
  const choice = choices.find((entry) => entry.value === wanted)
  const newer =
    !panel && active !== null && head !== null && head > active && wanted === active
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
      {choices.length > 1 && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <Label htmlFor={selectId}>Definition shown</Label>
          <Select
            id={selectId}
            items={choices.map((entry) => ({ value: String(entry.value), label: entry.label }))}
            value={String(wanted)}
            onValueChange={(value) => {
              setPicked(Number(value))
              setSelected(null)
            }}
          />
        </div>
      )}
      {newer && (
        <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm">
          {`Version ${head} is newer than the active version.`}
          <Button
            type="button"
            variant="secondary"
            size="small"
            onClick={() => {
              setPicked(head)
              setSelected(null)
            }}
          >
            {`Show version ${head}`}
          </Button>
        </p>
      )}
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
        description={`${choice?.label ?? `Version ${version.version_number}`}, drawn from its definition. Select a step to jump to its description below.`}
      >
        {!panel && (show.can_manage === true || fromUrl) ? (
          <RunOverlayDiagram
            key={wanted}
            api={api}
            show={show}
            version={wanted}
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

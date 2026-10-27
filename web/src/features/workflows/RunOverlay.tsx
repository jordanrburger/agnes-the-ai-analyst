import { Button, Label, Select } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { lazy, Suspense, useCallback, useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { dateTime, FactList, SidePanel, StateView, type Fact } from '../../patterns'
import type { FlowStatus } from '../../patterns/flowLayout'
import { workflowsApi } from './api'
import { diagramModel, overlayFor, type DiagramModel } from './diagram'
import { RUN_KEY, RUNS_KEY } from './keys'
import { summarizeSteps } from './present'
import { isOpen, modeLabel, runMark, spanText, stepMark, stepName } from './runs'
import type { Definition, RunStep, WorkflowRunDetail, WorkflowShow } from './types'

const FlowDiagram = lazy(() =>
  import('../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

const POLL_MS = 4000

export function overlayStatuses(model: DiagramModel, steps: readonly RunStep[]) {
  const last = new Map<string, RunStep>()
  const count = new Map<string, number>()
  for (const step of steps) {
    last.set(step.step_path, step)
    count.set(step.step_path, (count.get(step.step_path) ?? 0) + 1)
  }
  const statuses: Record<string, FlowStatus> = overlayFor(model, [...last.values()])
  for (const node of model.nodes) {
    const meta = model.info.get(node.id)
    const current = statuses[node.id]
    if (!meta?.stepKey || meta.gate || !current) continue
    const total = count.get(meta.stepKey) ?? 0
    const simulated = steps.some(
      (step) => step.step_path === meta.stepKey && step.decision?.simulated === true,
    )
    const label = `${current.label}${total > 1 ? ` ×${total}` : ''}${simulated ? ' (simulated)' : ''}`
    statuses[node.id] = { ...current, label }
  }
  return statuses
}

function instanceFacts(steps: readonly RunStep[], now: Date): Fact[] {
  return steps.map((step) => {
    const started = step.started_at ? new Date(step.started_at).getTime() : null
    const finished = step.finished_at ? new Date(step.finished_at).getTime() : null
    const parts = [
      stepMark(step).label,
      `attempt ${step.attempts} of ${step.max_attempts}`,
      step.started_at ? `started ${dateTime(step.started_at, now)}` : 'not started',
      started !== null && finished !== null ? `took ${spanText(finished - started)}` : null,
    ].filter(Boolean)
    return { label: stepName(step), value: parts.join(' · ') }
  })
}

export function RunOverlayDiagram({
  api,
  show,
  plain,
  plainSelected,
  onPlainOpen,
}: {
  api: ApiClient
  show: WorkflowShow
  plain: DiagramModel
  plainSelected: string | null
  onPlainOpen: (id: string) => void
}) {
  const client = useMemo(() => workflowsApi(api), [api])
  const router = useRouter()
  const id = show.artifact_id
  const selectId = useId()
  const [chosen, setChosen] = useState<string | null>(null)
  const [opened, setOpened] = useState<string | null>(null)
  const runs = useQuery({
    queryKey: RUNS_KEY(id),
    queryFn: () => client.runsPage(id),
    retry: false,
  })
  const rows = runs.data?.rows ?? []
  const runId = chosen ?? rows[0]?.id ?? null
  const detail = useQuery({
    queryKey: runId ? RUN_KEY(id, runId) : ['workflows', id, 'run', 'none'],
    queryFn: () => client.run(runId as string),
    enabled: runId !== null,
    retry: false,
    refetchInterval: (state) => {
      if (state.state.status === 'error') return false
      const data = state.state.data as WorkflowRunDetail | undefined
      return data && isOpen(data.run) ? POLL_MS : false
    },
  })
  const pinned = detail.data && !detail.data.reduced ? detail.data.console : undefined
  const definition = pinned?.definition as Definition | null | undefined
  const model = useMemo(() => (definition ? diagramModel(definition) : null), [definition])
  const steps = useMemo(
    () => (detail.data?.steps ?? []) as unknown as RunStep[],
    [detail.data?.steps],
  )
  const rootId = detail.data?.run.id
  const rootSteps = useMemo(() => steps.filter((step) => step.run_id === rootId), [steps, rootId])
  const statuses = useMemo(
    () => (model ? overlayStatuses(model, rootSteps) : undefined),
    [model, rootSteps],
  )
  const described = useMemo(() => (definition ? summarizeSteps(definition) : []), [definition])
  const open = useCallback((nodeId: string) => setOpened(nodeId), [])
  const [now] = useState(() => new Date())

  const shown = model && statuses ? model : plain
  const info = opened ? model?.info.get(opened) : undefined
  const mine = info?.stepKey ? rootSteps.filter((step) => step.step_path === info.stepKey) : []
  const node = opened ? model?.nodes.find((n) => n.id === opened) : undefined
  const does = info ? described.find((entry) => entry.path === info.path) : undefined

  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {rows.length > 0 && (
        <div className="tw:flex tw:flex-col tw:gap-1">
          <Label htmlFor={selectId}>Show the state of a run</Label>
          <Select
            id={selectId}
            items={rows.map((run) => ({
              value: run.id,
              label: `${modeLabel(run)} · ${dateTime(run.started_at ?? run.created_at, now)} · ${runMark(run).label}`,
            }))}
            value={runId ?? ''}
            onValueChange={(value) => {
              setChosen(value)
              setOpened(null)
            }}
          />
          {pinned?.definition_version != null && (
            <span>{`Drawn from version ${pinned.definition_version}, the version this run used.`}</span>
          )}
        </div>
      )}
      <Suspense fallback={<StateView state="loading" message="Drawing the workflow…" />}>
        <FlowDiagram
          label="Workflow diagram"
          nodes={shown.nodes}
          edges={shown.edges}
          statuses={model && statuses ? statuses : undefined}
          selectedId={model && statuses ? opened : plainSelected}
          onOpen={model && statuses ? open : onPlainOpen}
        />
      </Suspense>
      <SidePanel
        open={opened !== null && info !== undefined}
        onOpenChange={(next) => {
          if (!next) setOpened(null)
        }}
        title={node?.title ?? 'Step'}
        subtitle={runId ? 'In the selected run' : undefined}
        closeLabel="Close step"
      >
        <div className="tw:flex tw:flex-col tw:gap-4">
          <FactList
            layout="properties"
            label="What this step does"
            facts={[{ label: 'What it does', value: does?.text ?? '—' }]}
          />
          {mine.length === 0 ? (
            <StateView state="empty" message="This step has not been reached in this run." />
          ) : (
            <FactList layout="properties" label="Its instances" facts={instanceFacts(mine, now)} />
          )}
          {runId && (
            <div>
              <Button
                type="button"
                variant="secondary"
                size="small"
                onClick={() =>
                  void router.navigate({
                    href: `/workflows/${encodeURIComponent(id)}?tab=runs&run=${encodeURIComponent(runId)}`,
                  })
                }
              >
                Open this run
              </Button>
            </div>
          )}
        </div>
      </SidePanel>
    </div>
  )
}

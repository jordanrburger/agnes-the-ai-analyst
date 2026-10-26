import { useEffect, useState } from 'react'
import { createPortal, flushSync } from 'react-dom'
import { ArtifactResult } from './ArtifactResult'
import {
  ARTIFACT,
  CLEAR,
  NOTICE,
  NOTICE_RETIRE,
  RUN,
  RUN_UPDATE,
  RUNS_SETTLE,
  STEP,
  asArtifact,
  asNotice,
  asRun,
  asRunUpdate,
  asStepPatch,
  idOf,
  type ArtifactDetail,
  type NoticeDetail,
  type Step,
} from './events'
import { Notice } from './Notice'
import { RunGroup } from './RunGroup'

type Run = { id: string; slot: HTMLElement; live: boolean; recovered: boolean; steps: Step[] }

type Item =
  | { kind: 'notice'; notice: NoticeDetail }
  | { kind: 'artifact'; artifact: ArtifactDetail }
  | { kind: 'run'; run: Run }

function patchRun(list: Item[], id: string, change: (run: Run) => Run): Item[] {
  return list.map((item) =>
    item.kind === 'run' && item.run.id === id ? { kind: 'run', run: change(item.run) } : item,
  )
}

export function TranscriptItemsIsland({ mount }: { mount: HTMLElement }) {
  const [items, setItems] = useState<Item[]>([])
  const [retired, setRetired] = useState<ReadonlySet<string>>(new Set())

  useEffect(() => {
    const onNotice = (e: Event) => {
      const notice = asNotice((e as CustomEvent).detail)
      if (notice) flushSync(() => setItems((list) => [...list, { kind: 'notice', notice }]))
    }
    const onArtifact = (e: Event) => {
      const artifact = asArtifact((e as CustomEvent).detail)
      if (artifact) flushSync(() => setItems((list) => [...list, { kind: 'artifact', artifact }]))
    }
    const onRun = (e: Event) => {
      const run = asRun((e as CustomEvent).detail)
      if (run)
        flushSync(() =>
          setItems((list) => [
            ...list,
            { kind: 'run', run: { ...run, recovered: false, steps: [] } },
          ]),
        )
    }
    const onStep = (e: Event) => {
      const patch = asStepPatch((e as CustomEvent).detail)
      if (!patch) return
      const { runId, stepId, ...fields } = patch
      flushSync(() =>
        setItems((list) =>
          patchRun(list, runId, (run) => {
            const known = run.steps.some((s) => s.stepId === stepId)
            const steps = known
              ? run.steps.map((s) => (s.stepId === stepId ? { ...s, ...fields } : s))
              : [
                  ...run.steps,
                  { stepId, tool: '', present: '', past: '', state: 'unknown' as const, ...fields },
                ]
            return { ...run, steps }
          }),
        ),
      )
    }
    const onRunUpdate = (e: Event) => {
      const update = asRunUpdate((e as CustomEvent).detail)
      if (update)
        flushSync(() =>
          setItems((list) =>
            patchRun(list, update.id, (run) => ({ ...run, recovered: update.recovered })),
          ),
        )
    }
    const onSettle = () => {
      flushSync(() =>
        setItems((list) =>
          list.map((item) =>
            item.kind === 'run' && item.run.live
              ? {
                  kind: 'run',
                  run: {
                    ...item.run,
                    live: false,
                    steps: item.run.steps.map((s) =>
                      s.state === 'running' ? { ...s, state: 'stopped' as const } : s,
                    ),
                  },
                }
              : item,
          ),
        ),
      )
    }
    const onRetire = (e: Event) => {
      const id = idOf((e as CustomEvent).detail)
      if (id) setRetired((s) => new Set(s).add(id))
    }
    const onClear = () => {
      setItems([])
      setRetired(new Set())
    }
    document.addEventListener(NOTICE, onNotice)
    document.addEventListener(ARTIFACT, onArtifact)
    document.addEventListener(NOTICE_RETIRE, onRetire)
    document.addEventListener(CLEAR, onClear)
    document.addEventListener(RUN, onRun)
    document.addEventListener(STEP, onStep)
    document.addEventListener(RUN_UPDATE, onRunUpdate)
    document.addEventListener(RUNS_SETTLE, onSettle)
    mount.dataset.ready = '1'
    return () => {
      delete mount.dataset.ready
      document.removeEventListener(NOTICE, onNotice)
      document.removeEventListener(ARTIFACT, onArtifact)
      document.removeEventListener(NOTICE_RETIRE, onRetire)
      document.removeEventListener(CLEAR, onClear)
      document.removeEventListener(RUN, onRun)
      document.removeEventListener(STEP, onStep)
      document.removeEventListener(RUN_UPDATE, onRunUpdate)
      document.removeEventListener(RUNS_SETTLE, onSettle)
    }
  }, [mount])

  return (
    <>
      {items.map((item) =>
        item.kind === 'run'
          ? createPortal(
              <RunGroup
                steps={item.run.steps}
                live={item.run.live}
                recovered={item.run.recovered}
              />,
              item.run.slot,
              item.run.id,
            )
          : item.kind === 'notice'
            ? createPortal(
                <Notice notice={item.notice} retired={retired.has(item.notice.id)} />,
                item.notice.slot,
                item.notice.id,
              )
            : createPortal(
                <ArtifactResult
                  artifact={item.artifact.artifact}
                  undoable={item.artifact.undoable}
                />,
                item.artifact.slot,
                item.artifact.id,
              ),
      )}
    </>
  )
}

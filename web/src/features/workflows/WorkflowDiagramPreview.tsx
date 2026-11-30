import {
  lazy,
  Suspense,
  useEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { diagramModel, WORKFLOW_LANES } from './diagram'
import type { Definition, WorkflowListItem } from './types'

const FlowDiagram = lazy(() =>
  import('../../patterns/FlowDiagram').then((module) => ({ default: module.FlowDiagram })),
)

const FRAME_WIDTH = 960
const FALLBACK_SCALE = 0.3

function modelOf(preview: WorkflowListItem['preview']) {
  if (!preview) return null
  try {
    const model = diagramModel(preview as Definition)
    return model.nodes.length > 0 ? model : null
  } catch {
    return null
  }
}

export function WorkflowDiagramPreview({
  row,
  fallback,
  loading,
}: {
  row: WorkflowListItem
  fallback: ReactNode
  loading?: ReactNode
}) {
  const host = useRef<HTMLDivElement>(null)
  const [scale, setScale] = useState(FALLBACK_SCALE)
  const [near, setNear] = useState(typeof IntersectionObserver === 'undefined')
  const model = useMemo(() => modelOf(row.preview), [row.preview])
  const [drawn, setDrawn] = useState(false)

  useEffect(() => {
    const el = host.current
    if (!el || !near || drawn || typeof MutationObserver === 'undefined') return
    const check = () => {
      if (el.querySelector('.react-flow__node')) setDrawn(true)
    }
    check()
    const observer = new MutationObserver(check)
    observer.observe(el, { childList: true, subtree: true })
    return () => observer.disconnect()
  }, [near, drawn])

  useEffect(() => {
    const el = host.current
    if (!el || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => {
      const width = entry?.contentRect.width ?? 0
      if (width > 0) setScale(width / FRAME_WIDTH)
    })
    observer.observe(el)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const el = host.current
    if (!el || near || typeof IntersectionObserver === 'undefined') return
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) setNear(true)
      },
      { rootMargin: '200px' },
    )
    observer.observe(el)
    return () => observer.disconnect()
  }, [near])

  if (!model) return <>{fallback}</>
  const frame: CSSProperties = {
    width: FRAME_WIDTH,
    transform: `scale(${scale})`,
    transformOrigin: 'top left',
  }
  return (
    <div
      ref={host}
      data-diagram-preview=""
      className="tw:relative tw:min-h-0 tw:flex-1 tw:overflow-hidden tw:rounded-md tw:bg-card"
    >
      {drawn ? null : (
        <div className="tw:absolute tw:inset-0 tw:flex tw:items-center tw:overflow-hidden tw:p-2">
          {loading ?? fallback}
        </div>
      )}
      {near ? (
        <div
          inert
          aria-hidden
          className={
            drawn
              ? 'tw:pointer-events-none tw:absolute tw:left-0 tw:top-0'
              : 'tw:pointer-events-none tw:invisible tw:absolute tw:left-0 tw:top-0'
          }
          style={frame}
        >
          <Suspense fallback={null}>
            <FlowDiagram
              label={`Diagram of ${row.title ?? 'the workflow'}`}
              nodes={model.nodes}
              edges={model.edges}
              lanes={row.instance === true ? undefined : WORKFLOW_LANES}
              wrap
              preview
            />
          </Suspense>
        </div>
      ) : null}
    </div>
  )
}

import { useLayoutEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { SplitPaneContext } from './PaneHost'
import { SPLIT_QUERY, useNarrow } from './useNarrow'
import './SplitView.css'

const MIN_HEIGHT = 384

export interface SplitViewProps {
  list: ReactNode
  pane: ReactNode | null
  aside?: ReactNode
  asideOpen?: boolean
  empty?: ReactNode
}

function useViewportRest(ref: React.RefObject<HTMLElement | null>): number {
  const [height, setHeight] = useState(0)
  useLayoutEffect(() => {
    const measure = () => {
      const el = ref.current
      if (!el) return
      const top = el.getBoundingClientRect().top + window.scrollY
      setHeight(Math.max(MIN_HEIGHT, window.innerHeight - top))
    }
    measure()
    window.addEventListener('resize', measure)
    return () => window.removeEventListener('resize', measure)
  }, [ref])
  return height
}

export function SplitView({ list, pane, empty, aside, asideOpen = true }: SplitViewProps) {
  const ref = useRef<HTMLDivElement>(null)
  const height = useViewportRest(ref)
  const narrow = useNarrow(SPLIT_QUERY)
  const size = {
    '--split-view-height': height ? `${height}px` : undefined,
  } as CSSProperties
  return (
    <div ref={ref} className="split-view" style={size}>
      {narrow ? (
        <div className="split-view__column split-view__column--only">{pane ?? list}</div>
      ) : (
        <>
          <div className="split-view__column split-view__column--list" data-pane="list">
            {list}
          </div>
          <div className="split-view__column split-view__column--pane">
            <SplitPaneContext.Provider value={true}>
              {pane ?? empty ?? null}
            </SplitPaneContext.Provider>
          </div>
          {aside && pane ? (
            <div
              className="split-view__column split-view__column--aside"
              data-open={asideOpen || undefined}
              aria-hidden={asideOpen ? undefined : true}
              inert={!asideOpen}
            >
              <div className="split-view__aside">
                <SplitPaneContext.Provider value={true}>{aside}</SplitPaneContext.Provider>
              </div>
            </div>
          ) : null}
        </>
      )}
    </div>
  )
}

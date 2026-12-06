import {
  ResizableHandle,
  ResizablePanel,
  ResizablePanelGroup,
  type PanelImperativeHandle,
} from '@keboola/design'
import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type ReactNode,
} from 'react'
import { AsideWidthContext } from './AsideWidth'
import { SplitPaneContext } from './PaneHost'
import { SPLIT_QUERY, useNarrow } from './useNarrow'
import './SplitView.css'

const MIN_HEIGHT = 240
const CHROME_SETTLE_MS = 400
const ASIDE_DEFAULT = 440
const ASIDE_MIN = 320
const ASIDE_WIDE = '65%'
const PANE_MIN = 360

export interface SplitViewProps {
  list: ReactNode
  pane: ReactNode | null
  aside?: ReactNode
  asideOpen?: boolean
  resizableAside?: boolean
  empty?: ReactNode
  framed?: boolean
  paneKey?: string
  listWidth?: 'narrow'
  narrowQuery?: string
}

function bottomInsets(el: HTMLElement): number {
  let total = 0
  for (
    let node: HTMLElement | null = el;
    node && node !== document.body;
    node = node.parentElement
  ) {
    const style = window.getComputedStyle(node)
    total += parseFloat(style.marginBottom) || 0
    if (node !== el)
      total += (parseFloat(style.paddingBottom) || 0) + (parseFloat(style.borderBottomWidth) || 0)
  }
  return total
}

function useViewportRest(
  ref: React.RefObject<HTMLElement | null>,
  framed: boolean,
): string | undefined {
  const [offset, setOffset] = useState<number | undefined>(undefined)
  useLayoutEffect(() => {
    const measure = () => {
      const el = ref.current
      if (!el) return
      const top = el.getBoundingClientRect().top + window.scrollY
      setOffset(top + (framed ? bottomInsets(el) : 0))
    }
    measure()
    const parent = ref.current?.parentElement
    const observer =
      framed && parent && typeof ResizeObserver !== 'undefined' ? new ResizeObserver(measure) : null
    if (parent) observer?.observe(parent)
    let frame = 0
    const follow = (until: number) => {
      measure()
      if (performance.now() < until) frame = requestAnimationFrame(() => follow(until))
    }
    const chrome =
      typeof MutationObserver === 'undefined'
        ? null
        : new MutationObserver(() => {
            cancelAnimationFrame(frame)
            follow(performance.now() + CHROME_SETTLE_MS)
          })
    chrome?.observe(document.documentElement, { attributeFilter: ['data-chrome-hidden'] })
    window.addEventListener('resize', measure)
    return () => {
      observer?.disconnect()
      chrome?.disconnect()
      cancelAnimationFrame(frame)
      window.removeEventListener('resize', measure)
    }
  }, [ref, framed])
  return offset === undefined ? undefined : `max(${MIN_HEIGHT}px, calc(100dvh - ${offset}px))`
}

export function SplitView({
  list,
  pane,
  empty,
  aside,
  asideOpen = true,
  resizableAside = false,
  framed = false,
  paneKey,
  listWidth,
  narrowQuery = SPLIT_QUERY,
}: SplitViewProps) {
  const ref = useRef<HTMLDivElement>(null)
  const paneRef = useRef<HTMLDivElement>(null)
  const shownKey = useRef(paneKey)
  useEffect(() => {
    if (paneKey === undefined || paneKey === shownKey.current) return
    shownKey.current = paneKey
    paneRef.current?.scrollTo?.({ top: 0 })
  }, [paneKey])
  const height = useViewportRest(ref, framed)
  const narrow = useNarrow(narrowQuery)
  const asideRef = useRef<PanelImperativeHandle | null>(null)
  const [wide, setWide] = useState(false)
  const settled = useRef(false)
  const asideShown = resizableAside && !!aside && !!pane && asideOpen
  useEffect(() => {
    if (!asideShown) setWide(false)
  }, [asideShown])
  useEffect(() => {
    if (!settled.current) {
      settled.current = true
      return
    }
    asideRef.current?.resize(wide ? ASIDE_WIDE : ASIDE_DEFAULT)
  }, [wide])
  const collapse = useCallback(() => setWide(false), [])
  const asideWidth = useMemo(
    () => ({ wide, toggle: () => setWide((w) => !w), collapse }),
    [wide, collapse],
  )
  const size = {
    '--split-view-height': height,
  } as CSSProperties
  return (
    <div
      ref={ref}
      className={framed ? 'split-view split-view--framed' : 'split-view'}
      style={size}
      data-aside-open={asideShown ? '' : undefined}
      data-wide={asideShown && wide ? '' : undefined}
      data-list-width={listWidth}
    >
      {narrow ? (
        <div className="split-view__column split-view__column--only">{pane ?? list}</div>
      ) : (
        <>
          <div className="split-view__column split-view__column--list" data-pane="list">
            {list}
          </div>
          {resizableAside ? (
            <ResizablePanelGroup orientation="horizontal" className="split-view__group">
              <ResizablePanel id="split-pane" minSize={PANE_MIN}>
                <div ref={paneRef} className="split-view__column split-view__column--pane">
                  <SplitPaneContext.Provider value={true}>
                    {pane ?? empty ?? null}
                  </SplitPaneContext.Provider>
                </div>
              </ResizablePanel>
              {aside && pane && asideOpen ? (
                <>
                  <ResizableHandle />
                  <ResizablePanel
                    id="split-aside"
                    panelRef={asideRef}
                    defaultSize={ASIDE_DEFAULT}
                    minSize={ASIDE_MIN}
                  >
                    <div className="split-view__aside split-view__aside--fluid">
                      <AsideWidthContext.Provider value={asideWidth}>
                        <SplitPaneContext.Provider value={true}>{aside}</SplitPaneContext.Provider>
                      </AsideWidthContext.Provider>
                    </div>
                  </ResizablePanel>
                </>
              ) : null}
            </ResizablePanelGroup>
          ) : (
            <>
              <div ref={paneRef} className="split-view__column split-view__column--pane">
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
        </>
      )}
    </div>
  )
}
